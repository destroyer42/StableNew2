"""PHONE-RECENT-CLIPS in a real browser: a clip request the PC admits (make, continue, again) is listed in Create >
Recent once, and "Ask again" opens its sheet. The PC is stood in through the real sync API.

CI-only (the browser is not installed locally).
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook, open_action, wait_for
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

    # A sheet may have asked once already as it opened: only the request this check sends is the one to answer.
    before = {record["record_id"] for record in actions(gateway, "prepare")}
    hook(phone, "flow.check").click()
    wait_for(lambda: latest(gateway, "prepare")["record_id"] not in before, what="the check")
    shown = summary(gateway, action, title, 1)
    gateway.acknowledge(latest(gateway, "prepare")["record_id"], receipt={"action_summary": shown})
    assert shown["revision"] == REVISION
    hook(phone, "flow.go").click()
    confirmed = latest(gateway, "confirm")
    gateway.acknowledge(
        confirmed["record_id"], receipt={"job_ids": ["a" * 32], "action_summary": shown}
    )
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
