"""PHONE-CONTROL P8 (design 13.1, J8): the Queue tab against a real gateway, with the PC played through the sync API.

The queue section is published as the PC publishes it, and each ``queue_op`` is answered as the PC answers it.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from playwright.sync_api import expect

from tests.phone_e2e.harness import SCHEMA_VERSION, hook, pair, wait_for
from tests.phone_e2e.sizes import SIZES
from tests.review_gateway_service.labels_file import label

RECORDS = "/sync/v1/outbox"


def job(number: int, **fields: Any) -> dict[str, Any]:
    return {
        "job": f"job-{number:04}",
        "label": f"Pack “Forest” · row {number}",
        "detail": "txt2img · juggernaut",
        "phone": False,
        **fields,
    }


def snapshot(**changes: Any) -> dict[str, Any]:
    return {
        "paused": False,
        "held": "",
        "running": {**job(0), "stopping": False, "stage": "txt2img"},
        "queued": [job(1, priority="normal"), job(2, priority="normal", phone=True)],
        "queued_total": 2,
        "finished": [
            {**job(90), "status": "completed", "at": "2026-11-28T10:00:00Z"},
            {**job(91), "status": "failed", "at": "2026-11-28T09:00:00Z"},
        ],
        **changes,
    }


def publish(gateway, body: dict[str, Any]) -> None:
    """The PC's ``queue`` section; a running job is given a start time a minute ago."""

    if body.get("running"):
        body = {
            **body,
            "running": {**body["running"], "started_at": gateway.clock.stamp(minutes=-1)},
        }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    response = gateway.sync.put(
        "/sync/v1/catalog-sections/queue",
        json={
            "schema_version": SCHEMA_VERSION,
            "type": "catalog_section",
            "name": "queue",
            "revision": hashlib.sha256(canonical.encode()).hexdigest(),
            "published_at": gateway.clock.stamp(),
            "truncated": body["queued_total"] > len(body["queued"]),
            "body": body,
        },
    )
    assert response.status_code == 200, response.text


def controls(gateway) -> list[dict[str, Any]]:
    return [record for record in gateway.outbox() if record.get("kind") == "control_request"]


def next_request(phone, gateway) -> dict[str, Any]:
    """The one request the PC has not answered (an answered one leaves its outbox)."""

    [record] = wait_for(lambda: controls(gateway), what="a queue request", page=phone)
    return record


def answer(
    gateway, record: dict[str, Any], title: str, *, ask: bool = False, **fields: Any
) -> None:
    receipt: dict[str, Any] = {
        "action_summary": {
            "action": "queue_op",
            "revision": "b" * 64,
            "title": title,
            "lines": ["Pack “Forest” · row 0", "What the PC says it will do."],
            "job_count": 0,
            "queue_position": "none",
            "warnings": [],
            "expires_at": gateway.clock.stamp(minutes=30),
        }
    }
    if ask:
        receipt["result"] = {"queue_op": {"ask": True}}
    gateway.acknowledge(record["record_id"], receipt=receipt, **fields)


def open_queue(phone, gateway, body: dict[str, Any] | None = None) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    gateway.outbox_page()  # the PC has just been there
    if body is not None:
        publish(gateway, body)
    phone.locator("#tabs a", has_text="Queue").click()
    expect(phone.locator("#title")).to_have_text("Queue")


def params(record: dict[str, Any]) -> tuple[dict, dict]:
    request = record["control_request"]
    assert request["control"] == "queue_op"
    return request["target"], request["params"]


def sheet(phone):
    return phone.locator(".sheet")


def test_the_tab_shows_what_runs_waits_and_finished(phone, gateway) -> None:
    # PR-VID-UX-315: a video job's phase, step and ETA travel in the same stage line.
    phase = "sampling 3 of 20 · ~2m 10s left"
    open_queue(phone, gateway, snapshot(running={**job(0), "stopping": False, "stage": phase}))

    running = phone.locator(".queue-running")
    expect(running.locator("h2")).to_have_text("▶ Running Pack “Forest” · row 0")
    expect(running).to_contain_text(phase)
    expect(running.locator("#queue-elapsed")).to_have_text("1:00", timeout=1_000)
    expect(phone.locator("#queue-pc")).to_have_text("The PC is there.")
    expect(phone.get_by_role("heading", name="Up next on the PC (2)")).to_be_visible()
    expect(phone.locator("#view")).to_contain_text("from the phone")
    expect(phone.locator(".queue-row", has_text="row 91")).to_contain_text("failed")
    expect(phone.locator(".queue-row", has_text="row 90").get_by_role("button")).to_have_count(0)
    # The first waiting job is already next; the one behind it can be moved up.
    expect(
        phone.locator(".queue-row", has_text="row 1").get_by_role("button", name="Run next")
    ).to_have_count(0)
    expect(
        phone.locator(".queue-row", has_text="row 2").get_by_role("button", name="Run next")
    ).to_be_enabled()
    expect(phone.get_by_role("button", name="Sent ›")).to_be_visible()


def test_the_sections_are_in_order_with_today_apart_from_earlier(phone, gateway) -> None:
    finished = [
        {**job(90), "status": "completed", "at": gateway.clock.stamp()},
        {**job(91), "status": "failed", "at": gateway.clock.stamp(days=-2)},
    ]
    open_queue(phone, gateway, snapshot(finished=finished))

    expect(hook(phone, "queue.section-done")).to_have_text("Done today")
    order = phone.locator("#view > *").evaluate_all(
        "nodes => nodes.map((n) => n.dataset.hook"
        " || n.querySelector('h2')?.textContent.split(' · ')[1]).filter(Boolean)"
    )
    assert order == [
        "queue.section-pc",
        "queue.running",
        "queue.section-phone",
        "queued.waiting",
        "queue.section-next",
        "row 1",
        "row 2",
        "queue.section-done",
        "row 90",
        "queue.earlier",
        "row 91",
    ]
    expect(phone.locator("#view")).not_to_contain_text("coming soon")


def test_run_next_is_prepared_and_confirmed_with_one_tap(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())

    phone.locator(".queue-row", has_text="row 2").get_by_role("button", name="Run next").click()
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"job": "job-0002"}, {"step": "prepare", "op": "run_next"})
    expect(phone.get_by_role("button", name="Pause queue")).to_be_disabled()
    answer(gateway, prepare, "Run next")

    confirm = next_request(phone, gateway)
    assert params(confirm)[1] == {
        "step": "confirm",
        "op": "run_next",
        "prepared_record": prepare["record_id"],
        "summary_revision": "b" * 64,
    }
    expect(sheet(phone)).to_have_count(0)
    answer(gateway, confirm, "Run next")
    expect(phone.locator("#toast")).to_have_text("Moved to the front")
    expect(phone.get_by_role("button", name="Pause queue")).to_be_enabled()


def test_cancelling_the_running_job_asks_first_and_then_shows_stopping(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())

    phone.locator(".queue-running").get_by_role("button", name="Cancel job").click()
    prepare = next_request(phone, gateway)
    answer(gateway, prepare, "Cancel the running job?", ask=True)

    expect(sheet(phone).get_by_role("heading")).to_have_text("Cancel the running job?")
    assert controls(gateway) == [], "nothing is confirmed before the owner says so"
    sheet(phone).get_by_role("button", name="Keep it running").click()
    expect(sheet(phone)).to_have_count(0)
    phone.wait_for_timeout(300)
    assert controls(gateway) == [], "keeping it running sends nothing"

    phone.locator(".queue-running").get_by_role("button", name="Cancel job").click()
    prepare = next_request(phone, gateway)
    answer(gateway, prepare, "Cancel the running job?", ask=True)
    sheet(phone).get_by_role("button", name="Cancel the job").click()
    confirm = next_request(phone, gateway)
    assert params(confirm)[1]["step"] == "confirm" and params(confirm)[1]["op"] == "cancel"
    expect(phone.get_by_role("button", name="Pause queue")).to_be_disabled()
    answer(gateway, confirm, "Cancel the running job?")
    expect(phone.locator("#toast")).to_have_text("Stopping…")

    publish(gateway, snapshot(running={**job(0), "stopping": True}))
    expect(phone.locator(".queue-running h2")).to_have_text(
        "Stopping... Pack “Forest” · row 0", timeout=15_000
    )
    expect(phone.locator(".queue-running").get_by_role("button")).to_have_count(0)


def test_a_waiting_job_that_has_started_is_asked_about_before_it_is_stopped(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())

    phone.locator(".queue-row", has_text="row 1").get_by_role("button", name="Cancel job").click()
    prepare = next_request(phone, gateway)
    answer(gateway, prepare, "Cancel a waiting job")
    confirm = next_request(phone, gateway)
    answer(
        gateway,
        confirm,
        "Cancel the running job?",
        outcome="refused",
        reason_code="summary_changed",
    )

    sheet(phone).get_by_role("button", name="Cancel the job").click()
    again = next_request(phone, gateway)
    assert params(again)[1]["prepared_record"] == confirm["record_id"]


def waiting_row(phone, place: int):
    """The waiting job in this place, the first being 0; the running job's row stands above them."""

    return phone.locator(".queue-row:not(.queue-running)").nth(place)


def cancel_of(phone, place: int):
    return hook(waiting_row(phone, place), "queue.cancel")


def test_a_waiting_jobs_cancel_can_be_undone_and_then_sends_nothing(phone, gateway) -> None:
    phone.set_viewport_size({"width": SIZES[0][0], "height": SIZES[0][1]})
    open_queue(phone, gateway, ordered())
    row = waiting_row(phone, 1)
    # The list may be drawn again while it is measured: a button that is just gone has no box.
    box = lambda one: wait_for(one.bounding_box, what="the button's place", page=phone)  # noqa: E731
    first, cancel = box(hook(row, "queue.run-next")), box(cancel_of(phone, 1))
    assert cancel["x"] - (first["x"] + first["width"]) > 60, "Cancel job is away from Run next"
    assert cancel["height"] >= 43.5 and cancel["x"] + cancel["width"] <= SIZES[0][0]

    cancel_of(phone, 1).click()
    expect(row).to_contain_text(label("queue.cancel.row"))
    expect(row.locator("button")).to_have_count(0)
    phone.wait_for_timeout(1500)
    assert controls(gateway) == [], "nothing is sent while it can be undone"
    hook(phone, "kit.snackbar-undo").click()

    expect(cancel_of(phone, 1)).to_be_enabled()
    phone.wait_for_timeout(6000)
    assert controls(gateway) == []


def test_a_held_cancel_is_sent_when_its_time_is_over_on_any_tab(phone, gateway) -> None:
    open_queue(phone, gateway, ordered())

    cancel_of(phone, 1).click()
    cancel_of(phone, 2).click()  # the first has no Undo any more: it goes now
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"job": "job-0002"}, {"step": "prepare", "op": "cancel"})
    answer(gateway, prepare, "Cancel a waiting job")
    confirm = next_request(phone, gateway)
    assert params(confirm)[1]["step"] == "confirm"
    answer(gateway, confirm, "Cancel a waiting job")

    phone.evaluate("location.hash = '#/settings'")
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"job": "job-0003"}, {"step": "prepare", "op": "cancel"})
    answer(gateway, prepare, "Cancel a waiting job")
    assert params(next_request(phone, gateway))[1]["step"] == "confirm"


HIDE = """() => {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
  document.dispatchEvent(new Event('visibilitychange'));
}"""
NOTED = "localStorage.getItem('rg.queue.cancel-held')"


def test_a_held_cancel_is_asked_at_once_when_the_app_is_hidden(phone, gateway) -> None:
    open_queue(phone, gateway, ordered())

    cancel_of(phone, 1).click()
    expect(hook(phone, "kit.snackbar")).to_be_visible()
    phone.evaluate(HIDE)

    expect(hook(phone, "kit.snackbar")).to_have_count(0)  # Undo cannot be reached any more
    prepare = wait_for(lambda: controls(gateway), what="the cancel", timeout=3, page=phone)[0]
    assert params(prepare) == ({"job": "job-0002"}, {"step": "prepare", "op": "cancel"})
    answer(gateway, prepare, "Cancel a waiting job")
    confirm = next_request(phone, gateway)
    assert params(confirm)[1]["step"] == "confirm"
    answer(gateway, confirm, "Cancel a waiting job")
    # Nobody saw how it ended: the note stays, and the next visit drops it or shows it, as the queue then says.
    phone.wait_for_timeout(1500)
    assert phone.evaluate(NOTED) is not None


def test_a_held_cancel_that_ends_on_a_page_in_view_leaves_no_note(phone, gateway) -> None:
    open_queue(phone, gateway, ordered())

    cancel_of(phone, 1).click()
    assert phone.evaluate(NOTED) is not None
    prepare = wait_for(lambda: controls(gateway), what="the cancel", timeout=12, page=phone)[0]
    answer(gateway, prepare, "Cancel a waiting job")
    confirm = next_request(phone, gateway)
    answer(gateway, confirm, "Cancel a waiting job")
    wait_for(lambda: phone.evaluate(NOTED) is None, what="the note to go", page=phone)


def test_a_cancel_the_app_was_left_during_is_shown_at_the_next_visit(phone, gateway) -> None:
    open_queue(phone, gateway, ordered())
    cancel_of(phone, 1).click()
    expect(waiting_row(phone, 1)).to_contain_text(label("queue.cancel.row"))

    # The app is closed inside the six seconds: whatever went out, nobody is there for the PC's answer.
    phone.goto("about:blank")
    # What went out on leaving may reach the gateway after the page is gone: let it land before the PC answers it.
    phone.wait_for_timeout(1000)
    for record in controls(gateway):
        answer(gateway, record, "Cancel a waiting job")
    phone.goto(gateway.url)
    phone.locator("#tabs a[href='#/queue']").click()

    left = hook(phone, "queue.cancel-left")
    expect(left).to_contain_text("was not finished before the app was left")
    expect(left).to_contain_text(job(2)["label"])
    phone.wait_for_timeout(1500)
    assert controls(gateway) == [], "a cancel from an earlier visit is never sent again by itself"

    hook(left, "queue.cancel-again").click()  # one tap, with its Undo as ever
    expect(left).to_have_count(0)
    expect(waiting_row(phone, 1)).to_contain_text(label("queue.cancel.row"))
    hook(phone, "kit.snackbar-undo").click()
    expect(cancel_of(phone, 1)).to_be_enabled()
    assert phone.evaluate(NOTED) is None


def test_a_left_cancel_can_be_let_go_and_is_dropped_when_the_job_no_longer_waits(
    phone, gateway
) -> None:
    open_queue(phone, gateway, ordered())
    cancel_of(phone, 1).click()
    cancel_of(phone, 2).click()  # the first goes out now; the second is held
    phone.goto("about:blank")
    for record in controls(gateway):
        answer(gateway, record, "Cancel a waiting job")
    # Meanwhile the third job has started: it does not wait any more.
    body = ordered()
    publish(gateway, {**body, "queued": body["queued"][:2], "queued_total": 2})
    phone.goto(gateway.url)
    phone.locator("#tabs a[href='#/queue']").click()

    left = hook(phone, "queue.cancel-left")
    expect(left).to_have_count(1)
    expect(left).to_contain_text(job(2)["label"])
    hook(left, "queue.cancel-keep").click()
    expect(left).to_have_count(0)
    expect(cancel_of(phone, 1)).to_be_enabled()
    assert phone.evaluate(NOTED) is None
    assert controls(gateway) == []


def test_retry_pause_and_resume_ask_the_pc(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())

    phone.locator(".queue-row", has_text="row 91").get_by_role("button", name="Retry").click()
    prepare = next_request(phone, gateway)
    assert params(prepare) == ({"job": "job-0091"}, {"step": "prepare", "op": "retry"})
    gateway.acknowledge(
        prepare["record_id"],
        "refused",
        reason_code="action_unavailable",
        receipt={"detail": "choice_unavailable"},
    )
    expect(phone.locator("#toast")).to_have_text("That job is not there any more.")

    phone.get_by_role("button", name="Pause queue").click()
    pause = next_request(phone, gateway)
    assert params(pause) == ({}, {"step": "prepare", "op": "pause"})
    answer(gateway, pause, "Pause the queue")
    answer(gateway, next_request(phone, gateway), "Pause the queue")
    expect(phone.locator("#toast")).to_have_text("Paused")

    publish(gateway, snapshot(paused=True))
    phone.get_by_role("button", name="Resume queue").click(timeout=15_000)
    expect(phone.locator("#view")).to_contain_text("The queue is paused.")
    assert params(next_request(phone, gateway)) == ({}, {"step": "prepare", "op": "resume"})


def ordered(**changes: Any) -> dict[str, Any]:
    """The section of a PC that takes moves: three waiting jobs, each with the PC's time for it."""

    return snapshot(
        moves=True,
        chip={"state": "Running", "left": "3 left · about 5 min"},
        queued=[
            job(1, priority="normal", time="about 2 min"),
            job(2, priority="normal", time="time unknown"),
            job(3, priority="normal", time="about 3 min (rough)"),
        ],
        queued_total=3,
        **changes,
    )


def test_a_waiting_job_is_moved_by_the_pc(phone, gateway) -> None:
    open_queue(phone, gateway, ordered())
    expect(hook(phone, "queue.chip")).to_have_text("Running · 3 left · about 5 min")
    rows = phone.locator(".queue-row", has=hook(phone, "queue.move"))
    expect(rows).to_have_count(3)
    expect(rows.nth(1)).to_contain_text("time unknown")

    hook(rows.nth(0), "queue.move").click()
    expect(hook(phone, "queue.move-front")).to_be_disabled()
    expect(hook(phone, "queue.move-up")).to_be_disabled()
    expect(hook(phone, "queue.move-back")).to_be_enabled()
    hook(phone, "queue.move-close").click()

    hook(rows.nth(2), "queue.move").click()
    expect(hook(phone, "queue.move-down")).to_be_disabled()
    hook(phone, "queue.move-up").click()
    expect(sheet(phone)).to_have_count(0)
    asked = next_request(phone, gateway)
    assert params(asked) == ({"job": "job-0003"}, {"step": "prepare", "op": "move_up"})
    answer(gateway, asked, "Move up")
    confirmed = next_request(phone, gateway)
    assert params(confirmed)[1]["step"] == "confirm" and params(confirmed)[1]["op"] == "move_up"
    answer(gateway, confirmed, "Move up")
    expect(phone.locator("#toast")).to_have_text("Moved up")


def test_a_job_that_started_meanwhile_is_not_moved(phone, gateway) -> None:
    open_queue(phone, gateway, ordered())

    hook(phone, "queue.move").nth(1).click()
    hook(phone, "queue.move-back").click()
    asked = next_request(phone, gateway)
    assert params(asked) == ({"job": "job-0002"}, {"step": "prepare", "op": "move_back"})
    gateway.acknowledge(
        asked["record_id"],
        outcome="refused",
        reason_code="action_unavailable",
        receipt={"detail": "choice_unavailable"},
    )
    expect(phone.locator("#toast")).to_have_text("That job is not there any more.")


def test_an_older_pc_offers_no_moves(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())

    expect(phone.locator(".queue-row")).not_to_have_count(0)
    expect(hook(phone, "queue.move")).to_have_count(0)
    expect(hook(phone, "queue.chip")).to_have_count(0)


def test_a_paused_queue_says_who_paused_it_and_since_when(phone, gateway) -> None:
    note = {"by": "gpu-night", "since": "2026-11-27T08:05:00.000Z"}
    open_queue(phone, gateway, snapshot(paused=True, pause_note=note))

    before, after = label("queue.paused_by", who="gpu-night", when="\n").split("\n")
    shown = re.compile(re.escape(before) + r"\S+ \S+ \d{1,2}:\d{2}.*" + re.escape(after))
    expect(hook(phone, "queue.paused")).to_have_text(
        shown
    )  # another day: the date comes with the time

    publish(gateway, snapshot(paused=True))  # a PC that does not say it
    expect(hook(phone, "queue.paused")).to_have_text(label("queue.paused"))


def test_a_long_queue_is_shown_in_pages_with_how_many_wait(phone, gateway) -> None:
    waiting = [job(number, priority="normal") for number in range(1, 51)]
    open_queue(phone, gateway, snapshot(queued=waiting, queued_total=1_842))

    expect(phone.get_by_role("heading", name="Up next on the PC (1,842)")).to_be_visible()
    rows = phone.locator(".queue-row", has=phone.get_by_role("button", name="Cancel"))
    expect(rows).to_have_count(21)  # the running job and a page of 20
    phone.get_by_role("button", name="Show 20 more").click()
    expect(rows).to_have_count(41)
    phone.get_by_role("button", name="Show 10 more").click()
    expect(rows).to_have_count(51)
    expect(phone.locator("#view")).to_contain_text("1,792 more are waiting")


def test_while_the_pc_is_away_the_queue_is_shown_but_not_steered(phone, gateway) -> None:
    pair(phone, gateway, scopes=("review", "queue"))
    publish(gateway, snapshot())  # the PC sent this and has not asked for anything

    phone.locator("#tabs a", has_text="Queue").click()
    expect(phone.locator("#queue-pc")).to_have_text("The PC has not been seen.")
    expect(
        phone.locator(".queue-row", has_text="row 2").get_by_role("button", name="Cancel")
    ).to_be_disabled()
    expect(phone.get_by_role("button", name="Pause queue")).to_be_disabled()


def test_with_no_section_yet_the_tab_says_so_and_keeps_the_waiting_list(phone, gateway) -> None:
    open_queue(phone, gateway)

    expect(phone.locator("#view")).to_contain_text("The PC has not sent its queue yet.")
    phone.get_by_role("button", name="Sent ›").click()
    expect(phone.locator("#title")).to_have_text("Sent")
    phone.get_by_role("button", name="Back").click()
    expect(phone.locator("#title")).to_have_text("Queue")


def test_a_phone_that_may_not_queue_is_not_shown_the_queue(phone, gateway) -> None:
    publish(gateway, snapshot())
    pair(phone, gateway)

    phone.locator("#tabs a", has_text="Queue").click()
    expect(phone.locator("#view")).to_contain_text("not allowed to queue")
    expect(phone.locator(".queue-row")).to_have_count(0)


def test_a_forge_hold_names_the_image_jobs_and_not_the_video_ones(phone, gateway) -> None:
    """BUG-FORGE-WAIT (2026-11-28): the PC says ``backend`` only while image jobs wait for Forge; video still runs."""

    open_queue(phone, gateway, snapshot(held="backend"))

    expect(phone.locator("#view")).to_contain_text(
        "Picture jobs are waiting for Forge on the PC. Clip jobs still run."
    )


def test_a_leftover_engine_is_named_and_stopped_only_after_a_look(phone, gateway) -> None:
    left = "Forge left over from an earlier StableNew (12 min old, 2.0 GB PC memory)"
    why = "Forge keeps running out of graphics card memory. In use: Forge 9.0 GB"
    open_queue(phone, gateway, snapshot(held="video", held_reason=why, stray=left))
    expect(hook(phone, "queue.stray")).to_have_text(f"{left}.")

    hook(phone, "queue.stray-stop").click()
    prepared = next_request(phone, gateway)
    target, asked = params(prepared)
    assert target == {} and (asked["step"], asked["op"]) == ("prepare", "stop_stray")
    answer(gateway, prepared, "Stop the leftover engine")
    expect(sheet(phone).get_by_role("heading")).to_have_text("Stop the leftover engine")
    assert controls(gateway) == []  # nothing is confirmed until the button in the sheet

    hook(sheet(phone), "queue.stray-go").click()
    _target, confirmed = params(next_request(phone, gateway))
    assert (confirmed["step"], confirmed["op"]) == ("confirm", "stop_stray")
