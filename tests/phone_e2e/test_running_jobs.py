"""FARM-2A-4 in a real browser: the Queue tab with none, one and two running jobs, and an older PC's section."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.phone_e2e.harness import hook
from tests.phone_e2e.test_queue_tab import job, next_request, open_queue, params, snapshot
from tests.review_gateway_service.labels_file import label


def running(gateway, number: int, worker: str) -> dict:
    started = gateway.clock.stamp(minutes=-number)
    return {**job(number), "stopping": False, "started_at": started, "worker": worker}


def section(*jobs: dict) -> dict:
    first = {name: value for name, value in jobs[0].items() if name != "worker"} if jobs else None
    return snapshot(running=first, running_jobs=list(jobs))


def test_nothing_runs(phone, gateway) -> None:
    open_queue(phone, gateway, section())
    expect(phone.locator("#queue-pc")).to_be_visible()
    expect(hook(phone, "queue.running")).to_have_count(0)


def test_one_job_looks_the_same_from_an_older_pc(phone, gateway) -> None:
    one = running(gateway, 1, "local")
    open_queue(phone, gateway, section(one))
    row = hook(phone, "queue.running")
    expect(row).to_have_count(1)
    expect(row.locator("#queue-elapsed")).to_have_text("1:00", timeout=1_000)
    expect(hook(phone, "queue.running-on")).to_have_count(0)
    expect(hook(phone, "queue.running-cancel")).to_have_count(1)


def test_an_older_pc_sends_no_list(phone, gateway) -> None:
    open_queue(phone, gateway, snapshot())
    expect(hook(phone, "queue.running")).to_have_count(1)
    expect(hook(phone, "queue.running-on")).to_have_count(0)


def test_two_jobs_name_their_computers_and_each_has_its_own_cancel(phone, gateway) -> None:
    open_queue(phone, gateway, section(running(gateway, 1, "local"), running(gateway, 2, "mac")))
    expect(hook(phone, "queue.running-on")).to_have_text(
        [label("queue.running_on.local"), label("queue.running_on.mac")]
    )
    expect(phone.locator(".queue-clock")).to_have_text(["1:00", "2:00"], timeout=1_000)

    hook(phone, "queue.running-cancel").nth(1).click()
    target, asked = params(next_request(phone, gateway))
    assert target == {"job": job(2)["job"]} and asked["op"] == "cancel"
