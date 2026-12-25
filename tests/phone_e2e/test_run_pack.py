"""PHONE-CONTROL P3 in a real browser (journey J3): Create > a pack, pick rows, change a row's words for this run, set
the run's settings, see the job count, the PC's summary and Queue; and the same run saved to wait while the PC is away.
The PC is stood in through the real sync API; the pack's sections are what the PC would publish."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, label, pair, wait_for
from tests.phone_e2e.sizes import PHONE, viewport

PACK = "0123456789abcdef"
DIGEST = "d" * 64
REVISION = "ab" * 32
SOURCES = [
    "Batch runs 2: typed here",
    "Steps 30: the pack",
    "Sampler Euler: replaced by the model's rules (the PC's page says DPM++ 2M)",
]
ROWS = [
    {
        "index": 1,
        "positive": "misty path, golden light",
        "negative": "blurry",
        "loras": 0,
        "embeddings": 0,
    },
    {"index": 2, "positive": "old oak, low sun", "negative": "", "loras": 1, "embeddings": 0},
    {"index": 3, "positive": "red door, morning", "negative": "", "loras": 0, "embeddings": 0},
]

#: The start of the PC's run_pack set (src/app/phone_control/run_pack.py descriptor_set), as the PC publishes it.
RUN_SET = {
    "target": "run_pack",
    "settings_version": 2,
    "hint": "Every row runs with these.",
    "settings": [
        {
            "key": "model",
            "label": "Checkpoint",
            "kind": "choice",
            "choices": [
                {"id": "1234567890abcdef", "label": "juggernautXL.safetensors", "warnings": []}
            ],
        },
        {"key": "steps", "label": "Steps", "kind": "integer", "min": 1, "max": 200, "step": 1},
        {
            "key": "width",
            "label": "Width",
            "kind": "integer",
            "min": 256,
            "max": 2048,
            "step": 8,
            "unit": "px",
        },
        {
            "key": "loop_count",
            "label": "Batch runs",
            "kind": "integer",
            "min": 1,
            "max": 16,
            "step": 1,
        },
        {"key": "seed", "label": "Seed", "kind": "seed", "default": "keep"},
        {"key": "adetailer", "label": "ADetailer", "kind": "toggle"},
        {"key": "face_lora", "label": "Face pass keeps the character LoRA", "kind": "toggle"},
        {
            "key": "global_positive_prompt",
            "label": "Global positive prompt",
            "kind": "text",
            "max_length": 2000,
        },
        {
            "key": "apply_global_positive_txt2img",
            "label": "Add global positive",
            "kind": "toggle",
            "default": False,
        },
        {
            "key": "global_negative_prompt",
            "label": "Global negative prompt",
            "kind": "text",
            "max_length": 2000,
            "default": "blurry, watermark",
        },
        {
            "key": "apply_global_negative_txt2img",
            "label": "Add global negative",
            "kind": "toggle",
            "default": True,
        },
        {
            "key": "scheduler",
            "label": "Scheduler",
            "kind": "choice",
            "choices": [],
            "group": "advanced",
        },
    ],
}


def put_section(gateway, name: str, body: dict[str, Any]) -> None:
    section = {
        "schema_version": SCHEMA_VERSION,
        "type": "catalog_section",
        "name": name,
        "revision": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest(),
        "published_at": gateway.clock.stamp(),
        "truncated": False,
        "body": body,
    }
    response = gateway.sync.put(f"/sync/v1/catalog-sections/{name}", json=section)
    assert response.status_code == 200, response.text


def publish_pack(gateway) -> None:
    listed = [
        {
            "index": row["index"],
            "label": row["positive"],
            "positive": row["positive"],
            "has_negative": bool(row["negative"]),
        }
        for row in ROWS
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
                    "row_count": 3,
                    "pages": 1,
                    "rows": listed,
                }
            ]
        },
    )
    put_section(
        gateway,
        f"pack/{PACK}",
        {"pack": PACK, "digest": DIGEST, "page": 1, "pages": 1, "rows": ROWS},
    )
    put_section(gateway, "settings", {"sets": [RUN_SET]})


def controls(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record.get("kind") == "control_request"
        and record["control_request"]["params"]["step"] == step
    ]


def open_pack(phone, gateway, *, folded: bool = False) -> None:
    """``folded``: the picked model cannot run the pack, so its group in the list is closed."""
    phone.set_viewport_size(viewport(PHONE))  # the owner's check size
    pair(phone, gateway, scopes=("review", "queue"))
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.packs') !== null"),
        what="the pack list on the phone",
        page=phone,
    )
    phone.locator("#tabs a", has_text="Create").click()
    phone.get_by_role(
        "button", name=re.compile(r"^Prompt packs")
    ).click()  # PHONE-NAV: the list is a screen of its own
    expect(phone.locator("#title")).to_have_text("Prompt packs")
    if folded:
        phone.locator("details.pack-group summary").click()
    phone.get_by_role("button", name="Forest walk 3 rows").click()
    expect(phone.locator("#title")).to_have_text("Forest walk")


def fits_the_width(phone) -> bool:
    return phone.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    )


def test_a_pack_run_with_an_edited_row_and_settings_is_summarised_then_queued(
    phone, gateway
) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    gateway.outbox_page()  # the PC has just been there
    open_pack(phone, gateway)

    expect(phone.locator(".pack-row")).to_have_count(3)
    steps = hook(phone.locator("#sheet"), "flow.steps").locator("li")
    names = [label("flow.setup"), label("flow.check"), label("flow.queue")]
    expect(hook(phone, "flow.steps").locator("li")).to_have_text(names)
    expect(hook(phone, "create.options")).to_be_empty()  # nothing was run before
    expect(hook(phone, "create.go")).to_have_text(label("flow.check"))
    hook(phone, "create.go").click()
    expect(phone.get_by_text("Pick at least one row.")).to_be_visible()
    phone.get_by_label("Row 1", exact=True).check()
    phone.get_by_role("button", name="Edit row 2").click()
    expect(phone.get_by_text("It keeps its 1 LoRA as the pack has them.")).to_be_visible()
    phone.locator(".pack-field textarea").first.fill("old oak in the snow, low sun")
    phone.get_by_role("button", name="Use for this run").click()
    expect(phone.get_by_label("Row 2", exact=True)).to_be_checked()  # an edited row is run
    expect(phone.locator(".pack-row.edited")).to_contain_text("old oak in the snow, low sun")
    expect(phone.get_by_text("2 rows · batch runs as the PC has them")).to_be_visible()

    phone.get_by_text("Adjust options").click()
    expect(phone.get_by_label("Checkpoint").locator("option").first).to_have_text(
        "As the PC has it"
    )
    phone.get_by_label("Batch runs").fill("2")
    expect(phone.get_by_text("2 rows × 2 batch runs = 4 jobs")).to_be_visible()
    expect(hook(phone, "create.options")).to_have_text(
        label("flow.differs", options="Batch runs 2")
    )
    assert fits_the_width(phone)

    hook(phone, "create.go").click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"] == {
        "control": "run_pack",
        "target": {"pack": PACK, "digest": DIGEST},
        "params": {
            "step": "prepare",
            "rows": [1, 2],
            "row_edits": {"2": {"positive": "old oak in the snow, low sun"}},
            "settings": {"loop_count": 2},
            "settings_version": 2,
        },
    }
    summary = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "run_pack",
        "revision": REVISION,
        "title": "Run Forest walk",
        "lines": ["2 rows of Forest walk, each 2 times.", "The pack file is not changed."],
        "changes": [
            {"key": "loop_count", "label": "Batch runs", "from": "1", "to": "2"},
            {"key": "row_2", "label": "Row 2 prompt", "from": "", "to": "old oak in the snow"},
        ],
        "job_count": 4,
        "queue_position": "last",
        "warnings": [],
    }
    # UXM-05: what will run and why is part of the check, and of nothing after it.
    sources = {"short": SOURCES[:1], "full": SOURCES}
    checked = {**summary, "settings_sources": sources}
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": checked})
    expect(hook(phone, "flow.sources_short").locator("p")).to_have_text(SOURCES[:1])
    expect(hook(phone, "flow.sources_full")).to_be_hidden()
    hook(phone, "flow.sources_all").locator("summary").click()
    expect(hook(phone, "flow.sources_full").locator("p")).to_have_text(SOURCES)
    assert fits_the_width(phone)
    expect(phone.get_by_role("heading", name="Run Forest walk")).to_be_visible()
    expect(phone.get_by_text("Batch runs 1 → 2")).to_be_visible()
    expect(phone.get_by_text("Row 2 prompt: + old oak in the snow")).to_be_visible()
    expect(phone.get_by_text("4 jobs, joins the end of the queue")).to_be_visible()

    expect(steps).to_have_text(
        [label("flow.setup"), label("flow.check"), label("flow.queue_n", n=4)]
    )
    expect(hook(phone, "flow.go")).to_have_text(label("flow.queue_n", n=4))
    hook(phone, "flow.go").click()
    [confirmed] = wait_for(lambda: controls(gateway, "confirm"), what="the confirm", page=phone)
    assert confirmed["control_request"]["params"] == {
        "step": "confirm",
        "prepared_record": prepared["record_id"],
        "summary_revision": REVISION,
    }
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={"job_ids": [c * 32 for c in "abcd"], "action_summary": summary},
    )
    expect(phone.get_by_text("4 jobs admitted on the PC.", exact=False)).to_be_visible()


def test_a_check_from_a_pc_without_the_list_shows_no_empty_one(phone, gateway) -> None:
    publish_pack(gateway)
    gateway.outbox_page()  # the PC has just been there
    open_pack(phone, gateway)
    hook(phone, "create.row_tick").first.check()
    hook(phone, "create.go").click()
    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    summary = {
        "expires_at": gateway.clock.stamp(minutes=30),
        "action": "run_pack",
        "revision": REVISION,
        "title": "Run Forest walk",
        "lines": ["1 row of Forest walk."],
        "job_count": 1,
        "queue_position": "last",
        "warnings": [],
    }
    gateway.acknowledge(prepared["record_id"], receipt={"action_summary": summary})
    expect(hook(phone, "flow.go")).to_have_text(label("flow.queue"))
    expect(hook(phone, "flow.sources")).to_have_count(0)


def test_a_refusal_is_shown_on_the_pack_screen_in_the_packs_words(phone, gateway) -> None:
    publish_pack(gateway)
    gateway.outbox_page()
    open_pack(phone, gateway)
    phone.get_by_role("button", name="All rows").click()
    hook(phone, "create.go").click()

    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    assert prepared["control_request"]["params"]["rows"] == [1, 2, 3]
    gateway.acknowledge(
        prepared["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "source_changed"},
    )
    expect(phone.get_by_text("The pack changed on the PC.", exact=False)).to_be_visible()
    expect(phone.locator("#title")).to_have_text("Forest walk")


def test_too_many_jobs_are_refused_before_asking(phone, gateway) -> None:
    publish_pack(gateway)
    gateway.outbox_page()
    open_pack(phone, gateway)
    phone.get_by_role("button", name="All rows").click()
    phone.get_by_text("Adjust options").click()
    phone.get_by_label("Batch runs").fill("100")
    hook(phone, "create.go").click()

    expect(phone.get_by_text("At most 250 jobs at once", exact=False)).to_be_visible()
    assert controls(gateway, "prepare") == []


def test_with_the_pc_away_the_run_waits_in_the_outbox(phone, gateway) -> None:
    publish_pack(gateway)  # the PC never polls here, so the gateway has not seen it
    open_pack(phone, gateway)
    expect(phone.get_by_text("The PC is away", exact=False)).to_be_visible()
    phone.get_by_label("Row 3", exact=True).check()
    expect(hook(phone, "flow.steps").locator("li")).to_have_text(
        [label("flow.setup"), label("flow.later")]
    )
    expect(hook(phone, "create.go")).to_have_text(label("flow.later"))
    hook(phone, "create.go").click()
    expect(phone.locator("#toast")).to_have_text("Saved; the PC runs it when it can")

    [waiting] = wait_for(lambda: controls(gateway, "queue"), what="the waiting run", page=phone)
    assert waiting["control_request"] == {
        "control": "run_pack",
        "target": {"pack": PACK, "digest": DIGEST},
        "params": {"step": "queue", "rows": [3]},
    }
    phone.goto("/#/requests")
    expect(phone.get_by_role("heading", name="Run pack")).to_be_visible()


def test_the_global_prompts_are_offered_with_the_desktops_values_and_sent_only_when_changed(
    phone, gateway
) -> None:
    gateway.publish("one")
    publish_pack(gateway)
    gateway.outbox_page()
    open_pack(phone, gateway)

    phone.get_by_label("Row 1", exact=True).check()
    phone.get_by_text("Adjust options").click()
    negative = phone.get_by_label("Global negative prompt")
    expect(negative).to_have_attribute("placeholder", re.compile("blurry, watermark"))
    expect(phone.get_by_label("Add global negative")).to_be_checked()  # the desktop's own
    expect(phone.get_by_label("Add global positive")).not_to_be_checked()
    assert fits_the_width(phone)

    negative.fill("extra fingers")
    phone.get_by_label("Add global positive").check()
    hook(phone, "create.go").click()

    [prepared] = wait_for(lambda: controls(gateway, "prepare"), what="the prepare", page=phone)
    # Only what was changed is sent: the negative switch still matches the desktop's, so it says nothing.
    assert prepared["control_request"]["params"]["settings"] == {
        "global_negative_prompt": "extra fingers",
        "apply_global_positive_txt2img": True,
    }
    assert prepared["control_request"]["params"]["settings_version"] == 2


def publish_changed_pack(gateway, **changed: str) -> None:
    """The pack as saved again on the PC: another digest, and row 2 reads differently."""

    changed = changed or {"positive": "old oak, noon"}
    rows = [dict(row, **changed) if row["index"] == 2 else row for row in ROWS]
    digest = "e" * 64
    listed = [
        {
            "index": row["index"],
            "label": row["positive"],
            "positive": row["positive"],
            "has_negative": bool(row["negative"]),
        }
        for row in rows
    ]
    pack = {
        "id": PACK,
        "label": "Forest walk",
        "digest": digest,
        "row_count": 3,
        "pages": 1,
        "rows": listed,
    }
    put_section(gateway, "packs", {"packs": [pack]})
    put_section(
        gateway,
        f"pack/{PACK}",
        {"pack": PACK, "digest": digest, "page": 1, "pages": 1, "rows": rows},
    )


def ticked(phone) -> list[bool]:
    ticks = hook(phone, "create.row_tick")
    expect(ticks).to_have_count(3)
    return [ticks.nth(index).is_checked() for index in range(3)]


def test_chosen_rows_survive_a_page_reload(phone, gateway) -> None:
    publish_pack(gateway)
    gateway.outbox_page()
    open_pack(phone, gateway)
    hook(phone, "create.row_tick").nth(0).check()
    hook(phone, "create.row_tick").nth(1).check()

    phone.reload()

    expect(phone.locator("#title")).to_have_text("Forest walk")
    assert ticked(phone) == [True, True, False]
    expect(hook(phone, "create.pack-changed")).to_have_count(0)


def test_a_pack_that_changed_on_the_pc_keeps_the_rows_that_read_the_same(phone, gateway) -> None:
    publish_pack(gateway)
    gateway.outbox_page()
    open_pack(phone, gateway)
    hook(phone, "create.row_tick").nth(0).check()
    hook(phone, "create.row_tick").nth(1).check()

    publish_changed_pack(gateway)
    phone.reload()

    expect(phone.locator("#title")).to_have_text("Forest walk")
    wait_for(lambda: ticked(phone) == [True, False, False], what="row 1 still chosen", page=phone)
    expect(hook(phone, "create.pack-changed")).to_contain_text("1 of the rows")


def test_a_row_whose_negative_changed_on_the_pc_is_not_kept(phone, gateway) -> None:
    publish_pack(gateway)
    gateway.outbox_page()
    open_pack(phone, gateway)
    hook(phone, "create.row_tick").nth(1).check()

    publish_changed_pack(gateway, negative="washed out")
    phone.reload()

    expect(phone.locator("#title")).to_have_text("Forest walk")
    wait_for(lambda: ticked(phone) == [False, False, False], what="row 2 left out", page=phone)
    expect(hook(phone, "create.pack-changed")).to_contain_text("1 of the rows")
    phone.reload()
    expect(hook(phone, "create.row_tick")).to_have_count(3)
    expect(hook(phone, "create.pack-changed")).to_have_count(0)
