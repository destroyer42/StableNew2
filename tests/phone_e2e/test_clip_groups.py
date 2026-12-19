"""CLIP-REVIEW CR-3 in a real browser: a group of clip variants on the clip screen, at 375 x 812 and 412 x 915.

- a clip the PC put in a group opens the group view, with every member of the group, decided or not;
- the group view keeps at least 75% of the height under the header, flipping and side by side, with three and six clips;
- Keep and Delete decide the clip shown, and each decision says its group and whether it is the Best;
- one Best per group: marking another clip moves the mark;
- "Best, delete rest" keeps the Best and deletes the rest with no confirm, one Undo takes the whole group back;
- a member decided earlier stays decided and is shown greyed; "Open alone" shows one clip as the clip screen does;
- without the PC's ``clip_ratings`` a grouped clip is shown as it was.

Hosted Chromium cannot decode the clips' bytes (H.264 never plays there), so nothing relies on playback: the buttons wake
on the video's ``error`` as well as on its metadata.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import (
    RUN,
    SCHEMA_VERSION,
    decisions,
    hook,
    pair,
    png,
    ready,
    release_held,
    sha,
    wait_for,
)
from tests.phone_e2e.sizes import SIZES
from tests.phone_e2e.test_review_lanes_triage import LISTS, publish_lists, reason

GROUP = "0123456789abcdef"
#: The PC's lists as CR-3 leaves them: ratings, and "Too similar" for clips as well.
GROUP_LISTS: dict[str, Any] = {
    **LISTS,
    "clip_ratings": True,
    "reasons": [
        *LISTS["reasons"],
        reason("duplicate", "Too similar", 120, media=["image", "clip"]),
    ],
}
NAMES = "abcdef"

LAYOUT = """() => {
  const box = (node) => {
    const r = node.getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom, right: r.right };
  };
  const seen = (node) => {
    const r = node.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(node).display !== "none";
  };
  const stage = document.querySelector(".triage .stage.cg");
  const band = document.querySelector(".item-screen > .tray");
  const rest = document.querySelector(".actions .rest");
  const row = document.querySelector(".cr-members");
  const middles = [...new Set([...row.querySelectorAll("button")].map((n) => Math.round(box(n).y + box(n).height / 2)))];
  return {
    header: box(document.getElementById("bar")).bottom,
    stage: box(stage),
    band: box(band),
    actions: box(document.querySelector(".triage .item-bar")),
    clips: [...stage.querySelectorAll(".cg-clip")].filter(seen).map(box),
    rows: middles.length,
    rowFits: row.scrollWidth <= row.clientWidth + 1,
    restFits: rest.scrollHeight <= rest.clientHeight + 1 && rest.scrollWidth <= rest.clientWidth + 1,
    page: { scrollWidth: document.documentElement.scrollWidth, width: innerWidth, height: innerHeight },
  };
}"""


def publish_member(
    gateway, name: str, order: int, of: int, *, group: str | None = GROUP
) -> dict[str, str]:
    """One clip in the Movie clips section, the ``order``-th of ``of`` clips of a group (none when ``group`` is None).

    Its bytes are not a playable video: the journeys are about the decision."""

    blobs = {
        "thumb_320": png(32, 48, (60, 90, 200)),
        "mobile_video": f"mobile-{name}".encode() * 16,
        "original": f"original-{name}".encode() * 16,
    }
    types = {"thumb_320": "image/png", "mobile_video": "video/mp4", "original": "video/mp4"}
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "type": "item_manifest",
        "item": {"library_id": f"lib-{name:_<8}", "sha256": sha(blobs["original"])},
        "kind": "video",
        "duration_s": 5.0,
        "run_id": RUN,
        "created_at": gateway.clock.stamp(),
        "media": {
            variant: {"sha256": sha(data), "bytes": len(data), "content_type": types[variant]}
            for variant, data in blobs.items()
        },
        "display": {"model": "wan", "prompt_excerpt": "a lighthouse", "seed": 40 + order},
        "source": "video",
    }
    if group:
        manifest["clip_group"] = {
            "group": group,
            "order": order,
            "of": of,
            "varies": f"Seed {40 + order}",
        }
    response = gateway.sync.post("/sync/v1/items", json=manifest)
    assert response.status_code == 200, response.text
    by_digest = {sha(data): data for data in blobs.values()}
    for digest in response.json()["missing"]:
        uploaded = gateway.sync.put(f"/sync/v1/media/{digest}", content=by_digest[digest])
        assert uploaded.status_code in (200, 201), uploaded.text
    return manifest["item"]


def start(phone, gateway, size, *, members=3, lists=GROUP_LISTS, single=True) -> int:
    """A group of ``members`` clips (and one clip of no group, ``z``), the lists, and a phone that has read them.
    Returns how many clips there are to review."""

    for order in range(1, members + 1):
        publish_member(gateway, NAMES[order - 1], order, members)
    if single:
        publish_member(gateway, "z", 1, 1, group=None)
    publish_lists(gateway, lists)
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("Boolean(localStorage.getItem('rg.section.review_lists'))"),
        what="the lists on the phone",
        page=phone,
    )
    phone.set_viewport_size({"width": size[0], "height": size[1]})
    phone.reload()  # the home screen is drawn again with the lists
    return members + (1 if single else 0)


def open_group(phone, count: int) -> None:
    phone.locator("[data-segment='clip']").click()
    phone.get_by_role("button", name=f"Review all ({count})", exact=True).click()
    expect(phone.locator(".triage.crg")).to_be_visible()
    expect(phone.locator(".cg-clip")).not_to_have_count(0)
    ready(phone)


def button(phone, name: str):
    return phone.get_by_role("button", name=name, exact=True)


def best(phone):
    return hook(phone, "clipgroup.best")


def rest(phone):
    return hook(phone, "clipgroup.rest")


def pick(phone, number: int):
    phone.locator(".cg-pick").nth(number - 1).click()


def chip(phone, name: str):
    return phone.locator(".cr-ratings").get_by_role("button", name=re.compile(rf"^{name}"))


def sent(gateway, count: int) -> list[dict[str, Any]]:
    return wait_for(
        lambda: len(decisions(gateway.outbox())) == count and decisions(gateway.outbox()),
        what=f"{count} decisions",
    )


def by_clip(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {record["target"]["library_id"]: record["decision"] for record in records}


def clip_id(name: str) -> str:
    return f"lib-{name:_<8}"


def grouped(**extra: Any) -> dict[str, Any]:
    return {"v": 1, "group": GROUP, "group_size": 3, **extra}


# --- the view -----------------------------------------------------------------------------------------------------------


def test_a_clip_of_a_group_opens_the_group_with_every_member(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    assert count == 4

    open_group(phone, count)

    expect(phone.locator(".cg-clip")).to_have_count(3)
    expect(phone.locator(".cg-pick")).to_have_text(["1", "2", "3"])
    expect(phone.locator("#group-state")).to_contain_text("3 of 3 to decide")
    expect(phone.locator(".triage .stage > video")).to_have_count(
        0
    )  # the clip screen is not under it
    expect(rest(phone)).to_be_disabled()  # off until a Best is marked
    expect(hook(phone, "clipgroup.alone")).to_be_visible()


def test_the_group_has_delete_best_best_delete_rest_keep_in_that_order(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)
    order = phone.evaluate(
        "[...document.querySelectorAll(\"[data-hook='triage.decisions'] button\")]"
        ".map((b) => b.dataset.hook)"
    )
    assert order == ["clipgroup.delete", "clipgroup.best", "clipgroup.rest", "clipgroup.keep"]
    # the arrows are the strip's, not the bar's
    expect(hook(phone, "triage.previous")).to_be_visible()
    expect(hook(phone, "triage.next")).to_be_visible()


@pytest.mark.parametrize("members", [3, 6])
@pytest.mark.parametrize("side", [False, True], ids=["flip", "side"])
@pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
def test_the_group_keeps_three_quarters_of_the_screen(phone, gateway, size, side, members) -> None:
    count = start(phone, gateway, size, members=members)
    open_group(phone, count)
    if side:
        button(phone, "Flip or side by side").click()
    expect(phone.locator(".cg-pick")).to_have_count(members)
    chip(phone, "Motion").click()  # a chip row with something set takes no more room

    layout = phone.evaluate(LAYOUT)

    below = size[1] - layout["header"]
    share = layout["stage"]["height"] / below
    assert share >= 0.75, f"the clips have {share:.0%} of the screen under the header: {layout}"
    assert layout["band"]["height"] <= 4.25 * 16, f"the band is thin: {layout['band']}"
    assert layout["band"]["bottom"] <= layout["actions"]["y"] + 1, "the band is above the choices"
    assert layout["actions"]["bottom"] <= size[1], "the choices are on the screen"
    assert layout["rows"] == 1 and layout["rowFits"], f"the variants row is one line: {layout}"
    assert layout["restFits"], f"'Best, delete rest' fits its button: {layout}"
    assert layout["page"]["scrollWidth"] <= layout["page"]["width"], "no sideways scrolling"
    assert len(layout["clips"]) == (members if side else 1)
    assert all(clip["width"] > 20 and clip["height"] > 20 for clip in layout["clips"])
    assert all(clip["bottom"] <= layout["stage"]["bottom"] + 1 for clip in layout["clips"])


# --- Keep, Delete and the Best --------------------------------------------------------------------------------------


def test_a_decision_says_its_group_and_the_group_stays_until_every_clip_has_one(
    phone, gateway
) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)
    chip(phone, "Motion").click()

    hook(phone, "clipgroup.keep").click()

    expect(phone.locator("#group-state")).to_contain_text("2 of 3 to decide")
    expect(phone.locator(".cg-pick").first).to_have_text("1✓")
    expect(phone.locator(".triage.crg")).to_be_visible()  # the group is still on screen
    hook(
        phone, "clipgroup.delete"
    ).click()  # the next clip still to decide: no confirm, no reasons sheet
    release_held(phone)
    records = by_clip(sent(gateway, 2))
    assert records[clip_id("a")]["clip_review"] == grouped(motion="good")
    assert records[clip_id("b")]["verdict"] == "delete"
    assert (
        records[clip_id("b")]["clip_review"] == grouped()
    )  # a clip rated nothing still says its group


def test_one_best_per_group_and_the_mark_travels_with_the_decisions(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)

    pick(phone, 2)
    best(phone).click()
    expect(phone.locator(".cg-pick")).to_have_text(["1", "2★", "3"])
    pick(phone, 3)
    best(phone).click()  # the one mark moves
    expect(phone.locator(".cg-pick")).to_have_text(["1", "2", "3★"])
    pick(phone, 2)
    best(phone).click()
    pick(phone, 1)
    hook(
        phone, "clipgroup.delete"
    ).click()  # another clip is decided while the Best is marked: best is false
    pick(phone, 2)
    hook(phone, "clipgroup.keep").click()  # the clip marked: it is the Best

    release_held(phone)
    records = by_clip(sent(gateway, 2))
    assert records[clip_id("a")]["clip_review"] == grouped(best=False)
    assert records[clip_id("b")]["clip_review"] == grouped(best=True)
    expect(phone.locator(".cg-pick").nth(1)).to_have_text("2★")
    expect(best(phone)).to_be_disabled()  # the group has its Best: no other clip can be marked


def test_a_clip_deleted_is_never_the_best(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)
    pick(phone, 2)
    best(phone).click()

    hook(phone, "clipgroup.delete").click()

    expect(phone.locator(".cg-pick").nth(1)).to_have_text("2✗")
    release_held(phone)
    [record] = sent(gateway, 1)
    assert "best" not in record["decision"]["clip_review"]


# --- Best, delete rest ----------------------------------------------------------------------------------------------


def test_best_delete_rest_keeps_the_best_and_deletes_the_others_in_one_decision(
    phone, gateway
) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)
    pick(phone, 2)
    best(phone).click()
    expect(rest(phone)).to_be_enabled()
    expect(rest(phone)).to_have_accessible_name(re.compile("keeps Seed 42, deletes 2"))

    rest(phone).click()

    expect(phone.locator("#sheet")).to_have_count(0)  # no confirm for each clip (OD-C7)
    expect(phone.locator("#undo")).to_be_visible()
    release_held(phone)
    records = by_clip(sent(gateway, 3))
    assert records[clip_id("b")]["verdict"] == "keep"
    assert records[clip_id("b")]["clip_review"] == grouped(best=True)
    for name in "ac":
        assert records[clip_id(name)]["verdict"] == "delete"
        assert records[clip_id(name)]["clip_review"] == grouped(best=False)
        assert records[clip_id(name)]["reasons"] == ["duplicate"]  # "Too similar"
        assert records[clip_id(name)]["lists_revision"]


def test_one_undo_takes_the_whole_group_back(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)
    pick(phone, 2)
    best(phone).click()
    rest(phone).click()
    expect(phone.locator("#undo")).to_be_visible()

    phone.locator("#undo").click()  # one Undo, not one for each clip

    expect(phone.locator(".triage.crg")).to_be_visible()
    expect(phone.locator("#group-state")).to_contain_text("3 of 3 to decide")
    expect(phone.locator(".cg-clip.decided")).to_have_count(0)
    expect(phone.locator("#undo")).to_be_hidden()
    release_held(phone)
    phone.wait_for_timeout(500)
    assert decisions(gateway.outbox()) == []


def test_a_bad_rating_is_the_reason_so_no_too_similar_is_added(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)
    pick(phone, 3)
    chip(phone, "Motion").click()
    chip(phone, "Motion").click()  # bad
    pick(phone, 2)
    best(phone).click()

    rest(phone).click()
    release_held(phone)

    records = by_clip(sent(gateway, 3))
    assert records[clip_id("c")]["clip_review"] == grouped(motion="bad", best=False)
    assert "reasons" not in records[clip_id("c")]
    assert records[clip_id("a")]["reasons"] == ["duplicate"]


def test_best_delete_rest_gives_no_reason_a_pc_without_one_would_refuse(phone, gateway) -> None:
    lists = {
        **GROUP_LISTS,
        "reasons": LISTS["reasons"],
    }  # these lists have no "Too similar" for clips
    count = start(phone, gateway, SIZES[0], lists=lists)
    open_group(phone, count)
    pick(phone, 1)
    best(phone).click()

    rest(phone).click()
    release_held(phone)

    records = by_clip(sent(gateway, 3))
    assert all("reasons" not in records[clip_id(name)] for name in "bc")


# --- members decided before, one clip alone, an older PC ---------------------------------------------------------------


def test_a_member_decided_earlier_stays_decided_and_is_shown_greyed(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)
    hook(phone, "clipgroup.keep").click()
    release_held(phone)
    [record] = sent(gateway, 1)
    gateway.acknowledge(record["record_id"])

    phone.goto("/#/")
    open_group(phone, count - 1)  # the clip decided is no longer in the review stream ...

    expect(phone.locator(".cg-clip")).to_have_count(3)  # ... but is in its group
    expect(phone.locator(".cg-clip.decided")).to_have_count(1)
    expect(phone.locator(".cg-clip.decided figcaption")).to_contain_text("kept")
    expect(phone.locator("#group-state")).to_contain_text("2 of 3 to decide")
    pick(phone, 1)
    expect(hook(phone, "clipgroup.keep")).to_be_disabled()  # a decided clip is not decided again
    expect(hook(phone, "clipgroup.delete")).to_be_disabled()
    expect(best(phone)).to_be_disabled()


def test_open_alone_shows_the_clip_as_the_clip_screen_does(phone, gateway) -> None:
    count = start(phone, gateway, SIZES[0])
    open_group(phone, count)

    hook(phone, "clipgroup.alone").click()

    expect(phone.locator(".triage.cr")).to_be_visible()
    expect(phone.locator(".triage.crg")).to_have_count(0)
    expect(phone.locator(".triage .stage > video")).to_have_count(1)
    expect(phone.locator(".cr-then")).to_be_visible()


def test_without_ratings_from_the_pc_a_grouped_clip_looks_as_before(phone, gateway) -> None:
    start(phone, gateway, SIZES[0], lists=LISTS)  # lists that do not say clip_ratings

    phone.get_by_role("button", name="Review all (4)").click()

    expect(phone.locator(".triage .stage > video")).to_be_visible()
    expect(phone.locator(".triage.crg")).to_have_count(0)


def test_a_clip_of_no_group_is_the_clip_screen(phone, gateway) -> None:
    start(phone, gateway, SIZES[0], members=0)  # only "z", of no group

    phone.locator("[data-segment='clip']").click()
    phone.get_by_role("button", name="Review all (1)", exact=True).click()

    expect(phone.locator(".triage.cr")).to_be_visible()
    expect(phone.locator(".triage.crg")).to_have_count(0)
