"""PHONE-BATCH PB-3a follow-up (PR #683): the PC drops clips from a "Rate these N" sitting and says how many it left out.
A Rate lane of clips alone has nothing to rate, so the phone does not offer the button; a mix still does, and the PC's
own "N clips left out" line shows in the summary. The PC is stood in through the real sync API."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from tests.phone_e2e.harness import pair, wait_for
from tests.phone_e2e.test_review_lanes_triage import publish_lists
from tests.phone_e2e.test_review_lanes_view import (
    entry,
    lane,
    publish_lanes,
    requests,
    rows,
    summary,
)

QUEUE = ("review", "queue")


def rate_lane(phone, gateway, kinds: list[str]) -> None:
    """A Rate lane holding one waiting item for each of ``kinds`` ("image" or "clip"); the phone stands on it."""

    refs = [gateway.publish(f"r{index}", colour=index) for index in range(len(kinds))]
    listed = [
        entry(gateway, ref, **({"media": "clip"} if kind == "clip" else {}))
        for ref, kind in zip(refs, kinds, strict=True)
    ]
    publish_lanes(
        gateway,
        {
            "lanes": [
                lane("rework", []),
                lane("rate", listed),
                lane("gallery", []),
                lane("inbox", []),
                lane("done", []),
            ],
            "not_on_phone": {},
        },
    )
    publish_lists(gateway)
    pair(phone, gateway, scopes=QUEUE)
    for name in ("lanes", "review_lists"):
        wait_for(
            lambda name=name: phone.evaluate(f"Boolean(localStorage.getItem('rg.section.{name}'))"),
            what=f"{name} on the phone",
            page=phone,
        )
    phone.goto("/#/lanes/rate")
    expect(rows(phone, "Waiting")).to_have_count(len(kinds))


def test_a_lane_of_clips_alone_does_not_offer_rate_these(phone, gateway) -> None:
    rate_lane(phone, gateway, ["clip", "clip"])

    expect(phone.get_by_role("button", name=re.compile("Rate these"))).to_have_count(0)


def test_a_mixed_lane_offers_rate_these_and_shows_the_pcs_clips_left_out_line(
    phone, gateway
) -> None:
    rate_lane(phone, gateway, ["image", "clip"])
    phone.get_by_role("button", name="Rate these 2").click()

    (prepared,) = wait_for(lambda: requests(gateway, "prepare"), what="the lane_op prepare")
    assert prepared["control_request"]["control"] == "lane_op"
    assert len(prepared["control_request"]["target"]["items"]) == 2  # the PC leaves the clip out
    gateway.acknowledge(
        prepared["record_id"],
        receipt={
            "action_summary": {
                **summary(gateway, "lane_op", "Rates 1 picture"),
                "lines": [
                    "Rates 1 picture: 1 to 5.",
                    "1 clip left out: clips are not rated here.",
                ],
                "queue_position": "none",
            }
        },
    )

    expect(phone.get_by_text("1 clip left out: clips are not rated here.")).to_be_visible()
    expect(phone.get_by_role("button", name="Make the sitting")).to_be_visible()
