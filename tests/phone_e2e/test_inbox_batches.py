"""IG-5 in a real browser: the PC's idle-GPU inbox batches in the Queue tab, and Hold, Resume, Approve and Cancel.

The batch rows come from the queue section's ``batches`` (from the PC's own Queue panel snapshot). Hold is the queue
operation of ops.js with the batch id as its target: it confirms itself once the PC has answered the prepare, and
Resume is offered only where the PC says so. A PC with no ``batches`` (older, or its inbox off) shows nothing. The PC is
stood in through the real sync API; every wait is on something the page shows.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import wait_for
from tests.phone_e2e.test_queue_tab import (
    answer,
    controls,
    next_request,
    open_queue,
    params,
    snapshot,
)

BATCH = "lim-video-2026-12-08"
REASON = "limit test, Animate 1.3.0 at 121 frames"


def batch(**changes: Any) -> dict[str, Any]:
    return {
        "id": BATCH,
        "label": "LIM-VIDEO re-run",
        "reason": REASON,
        "state": "waiting for your work",
        "held": False,
        "can_hold": True,
        "can_resume": False,
        "intents": 1,
        "counts": {
            "waiting": 5,
            "running": 0,
            "done": 2,
            "failed": 0,
            "cancelled": 0,
            "not_admitted": 0,
        },
        **changes,
    }


def row(phone):
    return phone.locator(".queue-batch")


def test_a_batch_shows_its_reason_state_and_counts(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot(batches=[batch()], hold_all_batches=False))

    expect(phone.get_by_role("heading", name="Idle-GPU batches (1)")).to_be_visible()
    expect(row(phone).locator("h2")).to_have_text("LIM-VIDEO re-run")
    expect(row(phone)).to_contain_text(f"Why: {REASON}")
    expect(row(phone)).to_contain_text("waiting for your work")
    expect(row(phone)).to_contain_text("5 waiting, 0 running, 2 done")
    expect(row(phone).get_by_role("button", name="Hold")).to_be_enabled()
    expect(row(phone).get_by_role("button", name="Resume")).to_have_count(0)
    # A PC that says neither can_approve nor can_cancel is offered neither.
    expect(row(phone).get_by_role("button", name="Cancel batch")).to_have_count(0)
    expect(row(phone).get_by_role("button", name="Approve")).to_have_count(0)


def test_hold_is_asked_and_confirmed_with_the_batch_as_its_target(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot(batches=[batch()], hold_all_batches=False))

    row(phone).get_by_role("button", name="Hold").click()
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"batch": BATCH}, {"step": "prepare", "op": "hold"})
    expect(row(phone).get_by_role("button", name="Hold")).to_be_disabled()
    answer(gateway, prepare, "Hold this batch")

    confirm = next_request(phone, gateway)
    assert params(confirm) == (
        {"batch": BATCH},
        {
            "step": "confirm",
            "op": "hold",
            "prepared_record": prepare["record_id"],
            "summary_revision": "b" * 64,
        },
    )
    answer(gateway, confirm, "Hold this batch")
    expect(phone.locator("#toast")).to_have_text("Held")


def test_a_held_batch_offers_resume_and_the_pcs_refusal_is_read_out(phone, gateway) -> None:
    held = batch(state="held", held=True, can_hold=False, can_resume=True)
    open_queue(phone, gateway, snapshot(batches=[held], hold_all_batches=False))

    expect(row(phone).get_by_role("button", name="Hold")).to_have_count(0)
    row(phone).get_by_role("button", name="Resume").click()
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"batch": BATCH}, {"step": "prepare", "op": "resume"})
    gateway.acknowledge(
        prepare["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "operation_unsupported"},
    )

    expect(phone.locator("#toast")).to_contain_text("Hold all batches may be on there")
    assert [
        r for r in controls(gateway) if r["control_request"]["params"]["step"] == "confirm"
    ] == []


def test_hold_all_batches_is_said_and_a_pc_without_batches_shows_nothing(phone, gateway) -> None:
    open_queue(
        phone,
        gateway,
        snapshot(batches=[batch(state="held", held=True, can_hold=False)], hold_all_batches=True),
    )

    expect(phone.get_by_text("Hold all batches is on at the PC", exact=False)).to_be_visible()
    expect(row(phone).get_by_role("button", name="Resume")).to_have_count(0)

    from tests.phone_e2e.test_queue_tab import publish

    publish(gateway, snapshot())  # an older PC, or its inbox off: no batches field at all
    wait_for(
        lambda: row(phone).count() == 0,
        what="the batch rows gone with the field",
        page=phone,
    )
    expect(phone.get_by_role("heading", name="Up next on the PC (2)")).to_be_visible()


# -- approve and cancel (PHONE-IDLE-BATCH-OK) ----------------------------------------------------------------

DECIDE = [
    ("Approve", "inbox_approve", "Approve batch", "Batch approved"),
    ("Cancel batch", "inbox_cancel", "Cancel batch", "Batch cancelled"),
]


def open_decidable(phone, gateway):
    held = batch(
        state="needs your OK",
        detail="long_job",
        can_hold=False,
        can_approve=True,
        can_cancel=True,
    )
    open_queue(phone, gateway, snapshot(batches=[held], hold_all_batches=False))


def confirm_sheet(phone, gateway, button: str, op: str):
    row(phone).get_by_role("button", name=button).click()
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"batch": BATCH}, {"step": "prepare", "op": op})
    answer(gateway, prepare, "About this batch")
    expect(phone.get_by_role("dialog")).to_contain_text("About this batch")
    return prepare


def confirms(gateway):
    return [r for r in controls(gateway) if r["control_request"]["params"]["step"] == "confirm"]


@pytest.mark.parametrize("button, op, go, said", DECIDE)
def test_approve_and_cancel_are_sent_only_after_the_confirm(
    phone, gateway, button, op, go, said
) -> None:
    open_decidable(phone, gateway)
    prepare = confirm_sheet(phone, gateway, button, op)
    assert confirms(gateway) == []

    phone.get_by_role("dialog").get_by_role("button", name=go).click()

    confirm = next_request(phone, gateway)
    assert params(confirm) == (
        {"batch": BATCH},
        {
            "step": "confirm",
            "op": op,
            "prepared_record": prepare["record_id"],
            "summary_revision": "b" * 64,
        },
    )
    answer(gateway, confirm, "About this batch")
    expect(phone.locator("#toast")).to_have_text(said)


@pytest.mark.parametrize("button, op, go, said", DECIDE)
def test_backing_out_of_the_confirm_sends_nothing(phone, gateway, button, op, go, said) -> None:
    open_decidable(phone, gateway)
    confirm_sheet(phone, gateway, button, op)

    phone.get_by_role("dialog").get_by_role("button", name="Back").click()

    expect(phone.get_by_role("dialog")).to_be_hidden()
    expect(row(phone).get_by_role("button", name=button)).to_be_enabled()
    assert confirms(gateway) == []


def test_a_batch_that_is_no_longer_waiting_gets_a_plain_message(phone, gateway) -> None:
    open_decidable(phone, gateway)
    row(phone).get_by_role("button", name="Approve").click()
    prepare = next_request(phone, gateway)
    gateway.acknowledge(
        prepare["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "no_change"},
    )

    expect(phone.locator("#toast")).to_have_text("That batch is not waiting for an OK.")
    assert confirms(gateway) == []
