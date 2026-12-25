"""PHONE-RECENT-CLIPS in a real browser: a clip request the PC admits (make, continue, again) and each fix of an
admitted batch is listed in Create > Recent once, and "Ask again" opens its sheet. The PC is stood in through the real sync API.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e import test_batch_fixes as batch
from tests.phone_e2e.harness import hook, open_action, wait_for
from tests.phone_e2e.test_batch_clips import select
from tests.phone_e2e.test_clip_lab import (
    REVISION,
    latest,
    paired,
    publish_engines,
    summary,
)
from tests.phone_e2e.test_continue_clip import actions, publish_clip


def admit(phone, gateway, action: str, title: str) -> None:
    """Check with the PC, let it answer, press the outcome button and let it admit one job."""

    seen = {record["record_id"] for record in actions(gateway, "prepare")}
    hook(phone, "flow.check").click()
    # Continue has an opening prepare still unanswered: wait for this one, not "the newest so far".
    asked = wait_for(
        lambda: [r for r in actions(gateway, "prepare") if r["record_id"] not in seen],
        what="the checked prepare",
        page=phone,
    )[-1]
    shown = summary(gateway, action, title, 1)
    gateway.acknowledge(asked["record_id"], receipt={"action_summary": shown})
    assert shown["revision"] == REVISION
    hook(phone, "flow.go").click()
    confirmed = latest(gateway, "confirm")
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": shown}
    )
    # The waiting sheet has a Close too; closed there, the phone never reads the answer. The last sheet has no steps.
    expect(hook(phone, "flow.steps")).to_have_count(0, timeout=15_000)
    hook(phone, "flow.close").click()
    wait_for(lambda: actions(gateway, "confirm") == [], what="the answered confirm", page=phone)


def listed_once_and_asked_again(phone, gateway, heading: str) -> None:
    phone.goto("/#/create/recent")
    phone.reload()  # kept on the phone
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    hook(phone, "create.recent-again").click()
    expect(phone.locator("#sheet h2")).to_contain_text(heading)


def test_a_made_clip_is_listed_and_asked_again(phone, gateway) -> None:
    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Make clip")
    admit(phone, gateway, "make_video", "Make a video")
    listed_once_and_asked_again(phone, gateway, "Make a clip")


def test_a_continued_clip_is_listed_and_asked_again(phone, gateway) -> None:
    publish_clip(gateway)
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Continue clip")
    wait_for(lambda: len(actions(gateway, "prepare")) == 1, what="the opening prepare", page=phone)
    # The opening prepare is answered by the PC like any other; the owner's own is the newest.
    admit(phone, gateway, "continue_clip", "Continue clip")
    listed_once_and_asked_again(phone, gateway, "Continue clip")


def test_a_clip_made_again_is_listed_once_however_often_it_is_asked(phone, gateway) -> None:
    publish_clip(gateway)
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    for _ in range(2):
        open_action(phone, "Again with changes")
        admit(phone, gateway, "rerun_clip", "Again with changes")
    listed_once_and_asked_again(phone, gateway, "Again with changes")


def test_an_admitted_fix_batch_is_listed_and_asked_again(phone, gateway) -> None:
    _refs, tiles = batch.start(phone, gateway, 2)
    select(phone, tiles, 2)
    batch.open_sheet(phone, "Fix hands", 2)
    hook(phone, "flow.check").click()
    for step in ("prepare", "confirm"):
        records = wait_for(
            lambda step=step: len(batch.fixes(gateway, step)) == 2 and batch.fixes(gateway, step),
            what=f"2 {step}s",
            page=phone,
        )
        for record in records:
            receipt = {"action_summary": batch.summary(gateway, "fix_hands")}
            if step == "confirm":
                receipt["job_ids"] = ["a" * 32]
            gateway.acknowledge(record["record_id"], receipt=receipt)
        if step == "prepare":
            hook(phone.locator(".sheet"), "flow.go").click()
    expect(phone.locator("#sheet h2")).to_have_text("Fix hands: 2 queued")
    phone.goto("/#/create/recent")
    phone.reload()
    expect(hook(phone, "create.recent-row")).to_have_count(2)
    hook(phone, "create.recent-again").first.click()
    expect(phone.locator("#sheet h2")).to_contain_text("Fix hands")


def send_and_close(phone, gateway) -> str:
    """Press the outcome button and close the sheet before the PC answers; gives the confirm's record id."""

    gateway.publish("one")
    publish_engines(gateway)
    paired(phone, gateway)
    hook(phone, "inbox.review-all").click()
    open_action(phone, "Make clip")
    hook(phone, "flow.check").click()
    asked = latest(gateway, "prepare")
    gateway.acknowledge(
        asked["record_id"],
        receipt={"action_summary": summary(gateway, "make_video", "Make a video", 1)},
    )
    hook(phone, "flow.go").click()
    hook(phone, "flow.close").click()
    expect(phone.locator("#sheet")).to_have_count(0)
    return latest(gateway, "confirm")["record_id"]


def admitted_answer(gateway) -> dict:
    shown = summary(gateway, "make_video", "Make a video", 1)
    return {"job_ids": ["a" * 32], "action_summary": shown}


def test_a_clip_is_listed_when_its_sheet_is_closed_while_sending(phone, gateway) -> None:
    confirmed = send_and_close(phone, gateway)
    phone.goto("/#/create/recent")
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    expect(hook(phone, "create.recent-state")).to_have_text("Sent to the PC…")
    assert [r["record_id"] for r in actions(gateway, "confirm")] == [confirmed]  # sent once
    gateway.acknowledge(confirmed, receipt=admitted_answer(gateway))
    expect(hook(phone, "create.recent-state")).to_have_count(0, timeout=30_000)
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    expect(phone.locator("#sheet")).to_have_count(0)  # nothing is drawn over the screen


def test_a_clip_refused_after_its_sheet_was_closed_says_why(phone, gateway) -> None:
    confirmed = send_and_close(phone, gateway)
    phone.goto("/#/create/recent")
    gateway.acknowledge(confirmed, "refused", reason_code="queue_unavailable")
    expect(hook(phone, "create.recent-state")).to_contain_text("Not queued:", timeout=30_000)
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    expect(phone.locator("#sheet")).to_have_count(0)


def test_an_answer_that_came_while_the_app_was_closed_is_read_in_recent(phone, gateway) -> None:
    confirmed = send_and_close(phone, gateway)
    # The gateway has the request before the phone has read its number; closed in between, the phone cannot ask for it.
    wait_for(
        lambda: phone.evaluate(
            "(localStorage.getItem('rg.start.recent') || '').includes('record')"
        ),
        what="the request's number kept on the phone",
        page=phone,
    )
    phone.goto("about:blank")
    gateway.acknowledge(confirmed, receipt=admitted_answer(gateway))
    phone.goto("/#/create/recent")
    expect(hook(phone, "create.recent-row")).to_have_count(1)
    expect(hook(phone, "create.recent-state")).to_have_count(0)
