"""REVIEW-LANES LANES-I in a real browser: a job's stage versions of one picture (txt2img, then ADetailer, ...) reviewed
together in compare, with Neither | This, Both | Final and ★ Final in the tray (a swipe only flips); one Undo per group; group tiles,
"Keep the rest" and batch select on groups; and a rework pair's new Neither.

Every outcome is asserted on the records the PC would list, in the order it would fetch them: LANES-H names the kept
member on a set-aside Delete only when the Keep came first.
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, decisions, hook, pair, release_held, swipe, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_review_lanes_triage import long_press, publish_lists

TWO = ("txt2img", "adetailer")
THREE = ("txt2img", "adetailer", "upscale")


def group_id(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def publish_group(
    gateway, name: str, stages: tuple[str, ...] = TWO, colour: int = 0
) -> list[dict[str, str]]:
    """One job's stage versions of one picture, as LANES-H labels them; returns the members in stage order."""

    path = "+".join(stages)
    return [
        gateway.publish(
            f"{name}s{order}",
            colour=colour + order,
            stage_group={
                "group": group_id(name),
                "order": order,
                "of": len(stages),
                "role": "final" if order == len(stages) else "earlier",
                "stage_path": path,
            },
        )
        for order in range(1, len(stages) + 1)
    ]


def start(phone, gateway, lists: bool = True) -> str | None:
    revision = publish_lists(gateway) if lists else None
    pair(phone, gateway, scopes=("review", "queue"))
    if lists:
        wait_for(
            lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
            what="the lists on the phone",
            page=phone,
        )
    return revision


def group_ready(phone) -> None:
    """The group's choices are on once both pictures loaded; the 250 ms after moving on is waited out."""

    expect(hook(phone, "stage.final")).to_be_enabled()
    phone.wait_for_timeout(300)


def review_all(phone, count: int) -> None:
    phone.get_by_role("button", name=f"Review all ({count})").click()
    group_ready(phone)


def records(gateway, count: int) -> list[dict[str, Any]]:
    """The decisions in the order the PC fetches them."""

    try:
        return wait_for(
            lambda: len(decisions(gateway.outbox())) == count and decisions(gateway.outbox()),
            what=f"{count} decisions",
        )
    except AssertionError:
        raise AssertionError(f"wanted {count}: {decisions(gateway.outbox())}") from None


def summary(found: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    return [
        (
            record["target"]["library_id"],
            record["decision"]["verdict"],
            record["decision"].get("pair", {}).get("role", ""),
        )
        for record in found
    ]


def ids(members: list[dict[str, str]]) -> list[str]:
    return [member["library_id"] for member in members]


def test_swipe_right_keeps_the_final_and_sets_the_earlier_version_aside(phone, gateway) -> None:
    txt2img, final = publish_group(gateway, "ga")
    start(phone, gateway)
    review_all(phone, 1)  # the home counts the group once
    expect(phone.locator("#state")).to_have_text("Which to keep?")
    expect(phone.locator(".compare figcaption")).to_have_text(["txt2img", "+ADetailer (final)"])
    expect(phone.locator(".modes .member")).to_have_count(0)  # two members: no strip
    hook(
        phone, "stage.final"
    ).click()  # Keep final (the stream's only entry, so the page goes home)
    release_held(phone)

    found = records(gateway, 2)
    assert summary(found) == [
        (final["library_id"], "keep", "chosen"),
        (txt2img["library_id"], "delete", "superseded"),
    ], "the Keep goes first"
    assert found[0]["decision"] == {
        "verdict": "keep",
        "favorite": False,
        "tags": [],
        "pair": {"group": group_id("ga"), "role": "chosen"},
    }
    assert found[1]["decision"] == {
        "verdict": "delete",
        "favorite": False,
        "tags": [],
        "pair": {"group": group_id("ga"), "role": "superseded"},
    }


def test_keep_both_sends_two_keeps_and_keep_this_keeps_the_earlier_version(phone, gateway) -> None:
    first = publish_group(gateway, "gb")
    second = publish_group(gateway, "gc", colour=2)
    start(phone, gateway)
    review_all(phone, 2)
    hook(phone, "stage.both").click()
    group_ready(phone)
    hook(phone, "stage.this").click()  # "This", the left picture
    release_held(phone)

    assert summary(records(gateway, 4)) == [
        (first[0]["library_id"], "keep", "both"),
        (first[1]["library_id"], "keep", "both"),
        (second[0]["library_id"], "keep", "chosen"),
        (second[1]["library_id"], "delete", "superseded"),
    ]


def test_neither_with_hands_puts_hands_on_both_and_rescue_keeps_the_final(phone, gateway) -> None:
    first = publish_group(gateway, "gd")
    second = publish_group(gateway, "ge", colour=2)
    revision = start(phone, gateway)
    review_all(phone, 2)
    hook(phone, "stage.neither").click()
    expect(phone.locator("#toast")).to_have_text("Neither kept")
    row = phone.locator(".chiprow")
    expect(row.locator(".chiprow-title")).to_have_text("Deleted · why?")
    row.get_by_role("button", name="Hands", exact=True).click()
    group_ready(phone)
    hook(phone, "stage.neither").click()
    row.get_by_role("button", name="Hands", exact=True).click()
    row.locator(".rescue").click()
    expect(row.locator(".chiprow-title")).to_have_text("Kept → Rework · Fix hands")
    release_held(phone)

    found = records(gateway, 4)
    assert summary(found) == [
        (first[0]["library_id"], "delete", "neither"),
        (first[1]["library_id"], "delete", "neither"),
        (
            second[1]["library_id"],
            "keep",
            "chosen",
        ),  # the rescue made the final a Keep: it goes first
        (second[0]["library_id"], "delete", "superseded"),
    ]
    by_id = {record["target"]["library_id"]: record["decision"] for record in found}
    for member in first:
        assert by_id[member["library_id"]]["reasons"] == ["hands"], "Hands on both"
        assert by_id[member["library_id"]]["lists_revision"] == revision
    kept = by_id[second[1]["library_id"]]
    assert kept["lane"] == {"id": "rework", "action": "fix_hands"} and kept["reasons"] == ["hands"]
    aside = by_id[second[0]["library_id"]]
    assert aside["verdict"] == "delete" and aside["reasons"] == ["hands"] and "lane" not in aside


def test_star_keeps_the_final_as_a_favourite_and_a_lane_goes_on_the_kept_member(
    phone, gateway
) -> None:
    txt2img, final = publish_group(gateway, "gm")
    gateway.publish("plain")
    revision = start(phone, gateway)
    review_all(phone, 2)
    hook(phone, "stage.favorite").click()  # ★ Final, the chip in the tray
    row = phone.locator(".chiprow")
    expect(row.locator(".chiprow-title")).to_have_text("★ Kept → Gallery (default)")
    row.get_by_role("button", name="Rate", exact=True).click()
    row.get_by_role("button", name="Why not the other? +", exact=True).click()
    row.get_by_role("button", name="Hands", exact=True).click()
    release_held(phone)

    found = records(gateway, 2)
    assert summary(found) == [
        (final["library_id"], "keep", "chosen"),
        (txt2img["library_id"], "delete", "superseded"),
    ]
    kept, aside = (record["decision"] for record in found)
    assert kept["favorite"] is True and kept["lane"] == {"id": "rate"}, (
        "the chip kept the favourite"
    )
    assert "reasons" not in kept and kept["lists_revision"] == revision
    assert aside["reasons"] == ["hands"] and "lane" not in aside and aside["favorite"] is False


def test_one_undo_restores_the_whole_group(phone, gateway) -> None:
    publish_group(gateway, "gf")
    gateway.publish("plain")
    start(phone, gateway)
    review_all(phone, 2)
    hook(phone, "stage.final").click()
    phone.locator("#undo").click()
    expect(phone.locator("#toast")).to_have_text("Undone")
    expect(phone.locator("#state")).to_have_text("Which to keep?")
    expect(phone.locator(".chiprow")).to_be_hidden()
    release_held(phone)
    phone.wait_for_timeout(500)
    assert decisions(gateway.outbox()) == [], "one Undo took back both members"


def test_forty_groups_kept_in_a_row_stay_one_decision_each(phone, gateway) -> None:
    groups = [publish_group(gateway, f"h{index:02d}", colour=index) for index in range(40)]
    start(phone, gateway, lists=False)
    review_all(phone, 40)
    for index in range(40):
        hook(phone, "stage.final").click()
        if index < 39:
            group_ready(phone)
    expect(hook(phone, "triage.summary")).to_contain_text("Nothing more to review")
    release_held(phone)

    found = records(gateway, 80)
    targets = [record["target"]["library_id"] for record in found]
    assert sorted(targets) == sorted(ids([m for group in groups for m in group])), (
        "one decision per member"
    )
    expected = []
    for txt2img, final in groups:
        expected += [
            (final["library_id"], "keep", "chosen"),
            (txt2img["library_id"], "delete", "superseded"),
        ]
    assert summary(found) == expected


def test_a_three_stage_group_has_a_member_strip_on_the_view_line(phone, gateway) -> None:
    members = publish_group(gateway, "gg", THREE)
    start(phone, gateway)
    review_all(phone, 1)
    strip = hook(phone, "stage.member")
    expect(strip).to_have_text(["txt2img", "+ADetailer"])
    expect(strip.nth(1)).to_have_attribute(
        "aria-pressed", "true"
    )  # the version just before the final
    expect(phone.locator(".compare figcaption")).to_have_text(["+ADetailer", "+Upscale (final)"])
    strip.nth(0).click()
    expect(phone.locator(".compare figcaption").first).to_have_text("txt2img")
    hook(phone, "stage.this").click()
    release_held(phone)

    assert summary(records(gateway, 3)) == [
        (members[0]["library_id"], "keep", "chosen"),
        (members[1]["library_id"], "delete", "superseded"),
        (members[2]["library_id"], "delete", "superseded"),
    ]


def box_of(phone, selector: str) -> dict[str, float]:
    found = phone.locator(selector).first.bounding_box()
    assert found, selector
    return found


@pytest.mark.parametrize("size", SIZES)
def test_a_group_gives_its_pictures_three_quarters_of_a_phone_screen(phone, gateway, size) -> None:
    """Owner, 2026-11-28 and 2026-11-29: the pictures get at least 75% of the height under the header; the choices are
    one compact row at the bottom, as tall as Delete, Favorite and Keep; a member strip adds no line; the per-item
    actions open in a sheet; and the chip row and Undo cover none of the choices."""

    plain = gateway.publish("plain", colour=5)
    publish_group(gateway, "gh", TWO, colour=3)
    publish_group(gateway, "gi", THREE, colour=4)
    start(phone, gateway)  # with the queue grant, so the per-item actions exist
    width, height = size
    phone.set_viewport_size({"width": width, "height": height})

    def measure(library_id: str, choice: str) -> dict[str, float]:
        phone.goto(f"/#/triage/{RUN}/{library_id}")
        expect(hook(phone, choice)).to_be_enabled()
        phone.wait_for_timeout(300)
        middles = [
            b["y"] + b["height"] / 2
            for b in (one.bounding_box() for one in phone.locator(".actions button").all())
        ]
        assert max(middles) - min(middles) <= 1, f"one row of choices: {middles}"
        last = hook(
            phone, "triage.last"
        )  # one item has the zone for the last decision under its choices
        under = last.bounding_box()["height"] if last.count() else 0
        return {
            "stage": box_of(phone, ".stage")["height"],
            "row": box_of(phone, ".actions")["height"] + under,
            "modes": box_of(phone, ".modes")["height"] if phone.locator(".modes").count() else 0,
        }

    single = measure(plain["library_id"], "triage.keep")
    two = measure("lib-ghs2____", "stage.final")
    room = height  # the app header is off the decide screen (PHONE-UX-07): the stage keeps three quarters of the screen
    assert phone.locator("#bar").is_hidden()
    assert two["stage"] >= 0.75 * room, f"{two['stage']} of {room} px of the screen"
    assert two["row"] <= single["row"] + 1, (
        "the choices take no more room than Delete, Favorite and Keep"
    )
    actions = box_of(phone, ".actions")
    # PHONE-UX-09B: the last decision's zone (3rem) is the bottom strip; the choices sit right above it
    zone = box_of(phone, '[data-hook="triage.last"]')
    assert abs(actions["y"] + actions["height"] - zone["y"]) <= 1, (
        "the choices sit above the last-decision zone"
    )
    assert zone["y"] + zone["height"] >= height - 1, (
        "the last-decision zone ends at the screen bottom"
    )
    expect(phone.locator(".triage .fixes")).to_have_count(0)
    phone.get_by_role("button", name="Actions for this picture").click()
    expect(phone.locator(".sheet .fixes")).to_be_visible()  # Fix face and the rest, in a sheet
    phone.keyboard.press("Escape")
    phone.goto(f"/#/run/{RUN}")

    three = measure("lib-gis3____", "stage.final")
    assert three == two, "the member strip shares the view toggles' line"

    phone.goto(f"/#/triage/{RUN}/lib-ghs2____")
    expect(hook(phone, "stage.neither")).to_be_enabled()
    hook(phone, "stage.neither").click()  # a decision, so the last decision has its chips
    phone.goto(f"/#/triage/{RUN}/lib-ghs2____")  # back to the group
    expect(hook(phone, "triage.last").locator(".chiprow")).to_be_visible()
    phone.wait_for_timeout(300)
    assert box_of(phone, ".stage")["height"] == two["stage"], "the chips take no room of their own"
    chips = box_of(phone, ".last .chiprow")
    choices = box_of(phone, ".actions")
    assert chips["y"] >= choices["y"] + choices["height"] - 1, "under the choices"
    assert chips["height"] <= 66, "two thin lines (owner, 2026-11-29)"
    undo = box_of(phone, "#undo")
    keep = box_of(phone, ".actions .keep")
    assert undo["y"] >= keep["y"] + keep["height"], "Undo stays in its strip below the choices"


def test_the_run_grid_shows_a_group_as_one_tile_and_keep_the_rest_keeps_finals(
    phone, gateway
) -> None:
    first = publish_group(gateway, "gj")
    second = publish_group(gateway, "gk", colour=2)
    plain = gateway.publish("plain", colour=4)
    start(phone, gateway, lists=False)
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(3)
    expect(phone.locator(".tile .badge.versions")).to_have_text(["2", "2"])
    phone.get_by_role("button", name="Keep the rest (3)").click()
    expect(phone.locator("#toast")).to_have_text("3 kept")
    expect(phone.locator(".tile.keep")).to_have_count(
        3
    )  # a group with its final kept is a kept tile

    assert summary(records(gateway, 5)) == [
        (first[1]["library_id"], "keep", "chosen"),
        (first[0]["library_id"], "delete", "superseded"),
        (second[1]["library_id"], "keep", "chosen"),
        (second[0]["library_id"], "delete", "superseded"),
        (plain["library_id"], "keep", ""),
    ]


def test_batch_select_deletes_every_member_of_a_group(phone, gateway) -> None:
    members = publish_group(gateway, "gl")
    plain = gateway.publish("plain", colour=4)
    revision = start(phone, gateway)
    phone.goto(f"/#/run/{RUN}")
    tiles = phone.locator(".grid .tile")
    expect(tiles).to_have_count(2)
    long_press(phone, tiles.nth(0))
    tiles.nth(1).click()
    phone.get_by_role("button", name="Delete ▾").click()
    phone.locator(".sheet").get_by_role("button", name="Artifacts").click()
    phone.get_by_role("button", name="Apply to 2").click()
    release_held(phone)

    found = records(gateway, 3)
    assert sorted(summary(found)) == sorted(
        [
            (members[0]["library_id"], "delete", "neither"),
            (members[1]["library_id"], "delete", "neither"),
            (plain["library_id"], "delete", ""),
        ]
    )
    assert all(record["decision"]["reasons"] == ["artifacts"] for record in found)
    assert all(record["decision"]["lists_revision"] == revision for record in found)


def test_an_ungrouped_gateway_shows_separate_items(phone, gateway) -> None:
    """Images published without a stage group (an older PC, or Final only) stay separate items, as today."""

    gateway.publish("t2i")
    gateway.publish("adetail", colour=2)
    start(phone, gateway, lists=False)
    phone.get_by_role("button", name="Review all (2)").click()
    expect(hook(phone, "triage.keep")).to_be_enabled()
    expect(phone.locator(".compare")).to_have_count(0)
    expect(hook(phone, "triage.position")).to_have_text("1 / 2")


def test_a_rework_pair_gains_neither(phone, gateway) -> None:
    original = gateway.publish("orig")
    result = gateway.publish(
        "result", run_id="20261125_120000_reprocess", parent=original, colour=2
    )
    start(phone, gateway, lists=False)
    phone.goto(f"/#/triage/{RUN}/{result['library_id']}")
    expect(phone.locator("#state")).to_have_text("Rework result: which is better?")
    neither = hook(phone, "compare.neither")
    expect(neither).to_be_enabled()
    neither.click()  # the run's last item: the page moves on to the grid
    release_held(phone)

    assert sorted(summary(records(gateway, 2))) == sorted(
        [(result["library_id"], "delete", ""), (original["library_id"], "delete", "")]
    )


def button_hooks(phone) -> list[str]:
    return phone.evaluate(
        "[...document.querySelectorAll(\"[data-hook='triage.decisions'] button\")]"
        ".map((b) => b.dataset.hook)"
    )


def test_a_stage_pair_has_four_buttons_and_a_swipe_flips_without_deciding(phone, gateway) -> None:
    publish_group(gateway, "gz")
    start(phone, gateway)
    review_all(phone, 1)
    # Neither | This, Both | Final; ★ Final is a chip in the tray, not a button of the bar.
    assert button_hooks(phone) == ["stage.neither", "stage.this", "stage.both", "stage.final"]
    expect(phone.locator("[data-hook='triage.tray'] [data-hook='stage.favorite']")).to_have_count(1)
    shown = phone.locator(".compare figure.shown figcaption")
    swipe(phone, -220, 0)  # from side by side a swipe opens the flip view on the other picture
    expect(shown).to_have_text("+ADetailer (final)")
    swipe(phone, 220, 0)
    expect(shown).to_have_text("txt2img")
    swipe(phone, 0, -220)
    phone.wait_for_timeout(500)
    release_held(phone)
    assert decisions(gateway.outbox()) == [], "a swipe decides nothing"
    expect(hook(phone, "stage.final")).to_be_enabled()
