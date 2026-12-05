"""PHONE-BATCH PB-5 in a real browser: Cancel waiting jobs of a batch from the receipt of Make clips and of a batched
fix, and from a batch's inbox group. The button asks (a ``queue_op`` cancel with the batch as its target), the PC's
summary (how many jobs wait, run and are done) is always shown first, and only Cancel waiting jobs there sends the
confirm. No button without the PC's say-so (the queue section's ``batch_cancel``). The PC is stood in through the real
sync API; every wait is on something the page shows."""

from __future__ import annotations

from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, pair, wait_for
from tests.phone_e2e.test_batch_clips import result, summary
from tests.phone_e2e.test_batch_clips import select as select_tiles
from tests.phone_e2e.test_batch_clips import start as clips_start
from tests.phone_e2e.test_batch_fixes import fixes
from tests.phone_e2e.test_batch_fixes import start as fixes_start
from tests.phone_e2e.test_batch_fixes import summary as fix_summary
from tests.phone_e2e.test_queue_tab import publish, snapshot

BATCH = "0b1c2d3e-aaaa-4bbb-8ccc-000000000001"
SUMMARY_REVISION = "b" * 64
QUEUE = ("review", "queue")


def publish_queue(gateway, *, offered: bool = True) -> None:
    publish(gateway, snapshot(**({"batch_cancel": True} if offered else {})))


def queue_ops(gateway, step: str) -> list[dict[str, Any]]:
    return [
        record
        for record in gateway.outbox()
        if record.get("kind") == "control_request"
        and record["control_request"]["control"] == "queue_op"
        and record["control_request"]["params"]["step"] == step
    ]


def cancel_summary(gateway, **more: Any) -> dict[str, Any]:
    return {
        "action": "queue_op",
        "revision": SUMMARY_REVISION,
        "title": "Cancel the waiting jobs of this batch",
        "lines": [
            "4 waiting jobs are removed from the queue.",
            "Not touched: 1 running, 2 finished. A job that has started keeps running.",
        ],
        "job_count": 0,
        "queue_position": "none",
        "warnings": [],
        "expires_at": gateway.clock.stamp(minutes=30),
        **more,
    }


def wait_queue_section(phone) -> None:
    wait_for(
        lambda: phone.evaluate("localStorage.getItem('rg.section.queue') !== null"),
        what="the queue section on the phone",
        page=phone,
    )


def queue_clips(phone, gateway, refs, ids) -> None:
    """Make clips for the selected pictures, answered as the PC answers; leaves the receipt on screen."""

    phone.get_by_role("button", name="Do ▾").click()
    phone.locator(".do-entry", has_text="Make clips").click()
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    [prepared] = wait_for(
        lambda: [
            r
            for r in gateway.outbox()
            if r.get("kind") == "control_request"
            and r["control_request"]["control"] == "clip_batch"
            and r["control_request"]["params"]["step"] == "prepare"
        ],
        what="the prepare",
        page=phone,
    )
    gateway.acknowledge(
        prepared["record_id"],
        receipt={"action_summary": summary(gateway, len(ids)), "result": result(refs, ids, [])},
    )
    phone.get_by_role("button", name=f"Queue {len(ids)}", exact=True).click()
    [confirmed] = wait_for(
        lambda: [
            r
            for r in gateway.outbox()
            if r.get("kind") == "control_request"
            and r["control_request"]["control"] == "clip_batch"
            and r["control_request"]["params"]["step"] == "confirm"
        ],
        what="the confirm",
        page=phone,
    )
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "job_ids": ["a" * 32] * len(ids),
            "action_summary": summary(gateway, len(ids)),
            "result": result(refs, ids, [], batch_id=BATCH),
        },
    )
    expect(phone.get_by_text("clips admitted on the PC.", exact=False)).to_be_visible()


def test_the_receipt_of_make_clips_cancels_the_waiting_jobs_after_the_pcs_summary(
    phone, gateway
) -> None:
    publish_queue(gateway)
    refs, tiles = clips_start(phone, gateway, 3)
    wait_queue_section(phone)
    ids = select_tiles(phone, tiles, 3)
    queue_clips(phone, gateway, refs, ids)

    phone.get_by_role("button", name="Cancel waiting jobs").click()
    [asked] = wait_for(lambda: queue_ops(gateway, "prepare"), what="the prepare", page=phone)
    assert asked["control_request"]["target"] == {"batch": BATCH}
    assert asked["control_request"]["params"] == {"step": "prepare", "op": "cancel"}
    # Nothing is cut yet: the PC's summary is shown and waits for the owner.
    gateway.acknowledge(
        asked["record_id"],
        receipt={
            "action_summary": cancel_summary(gateway),
            "result": {"queue_op": {"batch": {"waiting": 4, "running": 1, "done": 2}}},
        },
    )
    sheet = phone.locator(".sheet")
    expect(
        sheet.get_by_role("heading", name="Cancel the waiting jobs of this batch")
    ).to_be_visible()
    expect(sheet.get_by_text("4 waiting jobs are removed from the queue.")).to_be_visible()
    expect(sheet.get_by_text("Not touched: 1 running, 2 finished.", exact=False)).to_be_visible()
    assert queue_ops(gateway, "confirm") == []

    sheet.get_by_role("button", name="Cancel waiting jobs").click()
    [confirmed] = wait_for(lambda: queue_ops(gateway, "confirm"), what="the confirm", page=phone)
    assert confirmed["control_request"]["target"] == {"batch": BATCH}
    assert confirmed["control_request"]["params"] == {
        "step": "confirm",
        "prepared_record": asked["record_id"],
        "summary_revision": SUMMARY_REVISION,
        "op": "cancel",
    }
    gateway.acknowledge(
        confirmed["record_id"],
        receipt={
            "action_summary": cancel_summary(gateway),
            "result": {"queue_op": {"batch": {"waiting": 0, "running": 1, "removed": 4}}},
        },
    )
    expect(phone.locator("#toast")).to_have_text("Cancelled 4 waiting jobs")


def test_the_receipt_of_a_batched_fix_names_the_batch_the_phone_made(phone, gateway) -> None:
    publish_queue(gateway)
    _refs, tiles = fixes_start(phone, gateway, 3)
    wait_queue_section(phone)
    ids = select_tiles(phone, tiles, 2)
    phone.get_by_role("button", name="Do ▾").click()
    phone.locator(".do-entry", has_text="Fix hands").click()
    phone.get_by_role("button", name="Ask the PC", exact=True).click()
    prepares = wait_for(
        lambda: len(fixes(gateway, "prepare")) == 2 and fixes(gateway, "prepare"),
        what="2 prepares",
        page=phone,
    )
    made = {record["action_request"]["params"]["batch"]["id"] for record in prepares}
    assert len(made) == 1
    for record in prepares:
        gateway.acknowledge(
            record["record_id"], receipt={"action_summary": fix_summary(gateway, "fix_hands")}
        )
    phone.locator(".sheet").get_by_role("button", name="Queue 2", exact=True).click()
    confirms = wait_for(
        lambda: len(fixes(gateway, "confirm")) == 2 and fixes(gateway, "confirm"),
        what="2 confirms",
        page=phone,
    )
    for record in confirms:
        gateway.acknowledge(
            record["record_id"],
            receipt={"job_ids": ["a" * 32], "action_summary": fix_summary(gateway, "fix_hands")},
        )
    expect(phone.get_by_role("heading", name="Fix hands: 2 queued")).to_be_visible()
    assert ids  # the pictures the batch was made of

    phone.get_by_role("button", name="Cancel waiting jobs").click()

    [asked] = wait_for(lambda: queue_ops(gateway, "prepare"), what="the prepare", page=phone)
    assert asked["control_request"]["target"] == {"batch": made.pop()}


def test_without_the_pcs_say_so_there_is_no_button(phone, gateway) -> None:
    publish_queue(gateway, offered=False)  # an older PC, or a gateway without queue_batch
    refs, tiles = clips_start(phone, gateway, 2)
    wait_queue_section(phone)
    ids = select_tiles(phone, tiles, 2)

    queue_clips(phone, gateway, refs, ids)

    expect(phone.get_by_role("button", name="Open Queue")).to_be_visible()
    expect(phone.get_by_role("button", name="Cancel waiting jobs")).to_have_count(0)


def test_a_batch_group_in_the_inbox_has_the_button_and_a_summary_that_changed_is_shown_again(
    phone, gateway
) -> None:
    publish_queue(gateway)
    batch = {"batch_id": BATCH, "name": "Clips: Gentle motion · 3 pictures", "cell": {}}
    for index in range(3):
        gateway.publish(f"b{index}", colour=index, run_id=f"{RUN}_{index}", batch=batch)
    gateway.outbox_page()  # the PC has just been there
    pair(phone, gateway, scopes=QUEUE)
    wait_queue_section(phone)
    phone.goto(f"/#/run/batch%3A{BATCH}")
    expect(phone.locator(".grid .tile")).to_have_count(3)

    phone.get_by_role("button", name="Cancel waiting jobs").click()
    [asked] = wait_for(lambda: queue_ops(gateway, "prepare"), what="the prepare", page=phone)
    assert asked["control_request"]["target"] == {"batch": BATCH}
    gateway.acknowledge(asked["record_id"], receipt={"action_summary": cancel_summary(gateway)})
    sheet = phone.locator(".sheet")
    sheet.get_by_role("button", name="Cancel waiting jobs").click()

    [confirmed] = wait_for(lambda: queue_ops(gateway, "confirm"), what="the confirm", page=phone)
    # One of them started in between: the PC gives the new summary, and nothing is cut.
    gateway.acknowledge(
        confirmed["record_id"],
        outcome="refused",
        reason_code="summary_changed",
        receipt={
            "action_summary": cancel_summary(
                gateway,
                revision="c" * 64,
                lines=["3 waiting jobs are removed from the queue.", "Not touched: 2 running."],
            )
        },
    )
    expect(sheet.get_by_text("3 waiting jobs are removed from the queue.")).to_be_visible()
    sheet.get_by_role("button", name="Cancel waiting jobs").click()
    [second] = wait_for(
        lambda: [
            r for r in queue_ops(gateway, "confirm") if r["record_id"] != confirmed["record_id"]
        ],
        what="the second confirm",
        page=phone,
    )
    assert second["control_request"]["params"]["summary_revision"] == "c" * 64
    gateway.acknowledge(
        second["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "choice_unavailable"},
    )
    expect(phone.locator("#toast")).to_have_text(
        "That batch has nothing waiting or running any more."
    )


def test_a_run_folder_has_no_cancel_button(phone, gateway) -> None:
    publish_queue(gateway)
    gateway.publish("n0", colour=0)
    gateway.outbox_page()
    pair(phone, gateway, scopes=QUEUE)
    wait_queue_section(phone)
    phone.goto(f"/#/run/{RUN}")
    expect(phone.locator(".grid .tile")).to_have_count(1)

    expect(phone.get_by_role("button", name="Cancel waiting jobs")).to_have_count(0)
