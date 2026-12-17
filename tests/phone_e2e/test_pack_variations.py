"""PHONE-PACK-VARIATIONS in a real browser: a pack row's variations for this run, on a 375 x 812 phone.

The owner types and unticks values with the AI away, asks the AI for more, takes what they like, sees the job count and
queues. The PC (and its AI) is played through the sync API; words are neutral samples.
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport
from tests.phone_e2e.test_run_pack import (
    DIGEST,
    PACK,
    RUN_SET,
    controls,
    fits_the_width,
    put_section,
)

SLOT_ROWS = [
    {
        "index": 1,
        "positive": "misty path, [[weather]]",
        "negative": "",
        "loras": 0,
        "embeddings": 0,
    },
    {"index": 2, "positive": "old oak, low sun", "negative": "", "loras": 0, "embeddings": 0},
]


def publish_slot_pack(gateway, *, plain: int = 2) -> None:
    listed = [
        {
            "index": row["index"],
            "label": row["positive"],
            "positive": row["positive"],
            "has_negative": False,
        }
        for row in SLOT_ROWS
    ]
    put_section(
        gateway,
        "packs",
        {
            "packs": [
                {
                    "id": PACK,
                    "label": "Forest walk",
                    "digest": DIGEST,
                    "row_count": 2,
                    "pages": 1,
                    "rows": listed,
                }
            ]
        },
    )
    put_section(
        gateway,
        f"pack/{PACK}",
        {
            "pack": PACK,
            "digest": DIGEST,
            "page": 1,
            "pages": 1,
            "rows": SLOT_ROWS,
            "slots": [{"name": "weather", "count": 2, "values": ["rain", "fog"]}],
            "plain_variations": plain,
        },
    )
    put_section(gateway, "settings", {"sets": [RUN_SET]})


def edit_row_one(phone, gateway) -> None:
    phone.set_viewport_size(viewport(PHONE))
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.packs') !== null"),
        what="the pack list on the phone",
        page=phone,
    )
    phone.goto(f"/#/create/pack/{PACK}")
    phone.get_by_role("button", name="Edit row 1").click()


def test_values_by_hand_and_from_the_ai_are_counted_and_sent_for_this_run(phone, gateway) -> None:
    publish_slot_pack(gateway)
    gateway.outbox_page()
    edit_row_one(phone, gateway)
    total = phone.locator(".variations .pack-count")

    expect(total).to_have_text("This row: 2 variations")
    expect(phone.get_by_role("button", name="rain", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    phone.get_by_label("Add a variation to weather").fill("snow")
    phone.get_by_role("button", name="Add variation").click()
    phone.get_by_role("button", name="fog", exact=True).click()  # unticked
    expect(total).to_have_text("This row: 2 variations")
    assert fits_the_width(phone)

    phone.get_by_label("What should vary").fill("colder weather and the light")
    phone.get_by_role("button", name="Ask the AI for variations").click()
    [asked] = wait_for(lambda: controls(gateway, "prepare"), what="the ask", page=phone)
    assert asked["control_request"] == {
        "control": "assist",
        "target": {"pack": PACK, "digest": DIGEST},
        "params": {
            "step": "prepare",
            "ask": "slot_proposal",
            "for": "pack_row",
            "row": 1,
            "text": "colder weather and the light",
        },
    }
    answer = {
        "ask": "slot_proposal",
        "for": "pack_row",
        "suggestion_id": "a" * 32,
        "variations": [
            {"name": "weather", "values": ["hail", "sleet"]},
            {
                "name": "light",
                "values": ["dawn", "dusk"],
                "positive": "misty path, [[weather]], [[light]]",
                "why": "<b>x</b> A second thing to vary.",
            },
        ],
        "by": "local",
        "preview": False,
    }
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": {
                "expires_at": gateway.clock.stamp(minutes=30),
                "action": "assist",
                "revision": "d" * 64,
                "title": "Variation ideas",
                "lines": ["Nothing is added until you tick it."],
                "job_count": 0,
                "queue_position": "none",
                "warnings": [],
            },
            "result": {"assist": answer},
        },
    )
    more = phone.locator(".variation-idea", has_text="More for [[weather]]")
    new = phone.locator(".variation-idea", has_text="New slot [[light]]")
    expect(new).to_be_visible()
    expect(total).to_have_text("This row: 2 variations")  # nothing is applied without a tap
    assert phone.locator(".sheet b").count() == 0  # the AI's words are text
    more.get_by_role("button", name="sleet", exact=True).click()  # not this one
    more.get_by_role("button", name="Add these variations").click()
    new.get_by_role("button", name="Add this slot").click()
    expect(total).to_have_text("This row: 6 variations")  # rain, snow, hail x dawn, dusk
    assert fits_the_width(phone)

    phone.get_by_role("button", name="Use for this run").click()
    expect(phone.locator(".pack-row.edited")).to_contain_text("[[weather]] 3 variations")
    expect(phone.get_by_text("1 row × 6 variations", exact=False)).to_be_visible()
    assert fits_the_width(phone)
    phone.get_by_role("button", name="Check and queue").click()

    prepared = wait_for(
        lambda: [
            record
            for record in controls(gateway, "prepare")
            if record["control_request"]["control"] == "run_pack"
        ],
        what="the prepare",
        page=phone,
    )[0]
    assert prepared["control_request"]["params"] == {
        "step": "prepare",
        "rows": [1],
        "row_edits": {"1": {"positive": "misty path, [[weather]], [[light]]"}},
        "row_slots": [
            {"row": 1, "name": "weather", "values": ["rain", "snow", "hail"]},
            {"row": 1, "name": "light", "values": ["dawn", "dusk"]},
        ],
    }


def test_a_pack_that_runs_fewer_than_it_lists_says_so_and_no_change_sends_nothing(
    phone, gateway
) -> None:
    publish_slot_pack(gateway, plain=1)
    gateway.outbox_page()
    edit_row_one(phone, gateway)

    expect(phone.locator(".variations .pack-count")).to_contain_text(
        "The pack runs 1 of its 2 combinations"
    )
    phone.get_by_role("button", name="Use for this run").click()
    phone.get_by_label("Row 1", exact=True).check()
    phone.get_by_role("button", name="Check and queue").click()

    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"]["params"] == {"step": "prepare", "rows": [1]}
