"""PHONE-UX-20 in a real browser: the gateway says what changed, the phone reads it again, and without that the timers do.

The 2 s bounds are the package's promise for a change made elsewhere. Every fallback test makes the change only after
the stream is known to be gone, so nothing but a timer can bring it.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.phone_e2e.harness import RUN, hook, label, pair, ready, wait_for
from tests.phone_e2e.test_pc_away import publish_catalog
from tests.phone_e2e.test_queue_tab import job, snapshot
from tests.phone_e2e.test_queue_tab import publish as publish_queue

EVENTS = "/api/events"
SOON = 2_000  # ms: what "at once" means here
BLOCKED = (503, {"content-type": "text/plain"}, b"", 0)
# Playwright's page is always "visible": this is what the browser does when the app goes to the background.
SEEN = """(hidden) => {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  document.dispatchEvent(new Event("visibilitychange"));
}"""
# When the page asked for the stream, by its own clock.
TRIES = """window.tries = [];
const ask = window.fetch;
window.fetch = (url, ...rest) => {
  if (String(url).endsWith("/api/events")) window.tries.push(Date.now());
  return ask(url, ...rest);
};"""


def to_settings(phone) -> None:
    phone.evaluate("location.hash = '#/settings'")
    expect(hook(phone, "core.title")).to_have_text(label("core.settings"))


def live(phone, gateway) -> None:
    """Wait until the phone follows the stream, as About shows it, and go back Home."""

    to_settings(phone)
    expect(hook(phone, "core.live")).to_have_text(label("core.live_on"))
    phone.evaluate("location.hash = '#/'")
    expect(hook(phone, "core.title")).to_have_text(label("core.review"))


# --- a change made elsewhere ----------------------------------------------------------------------------------------


def test_new_pictures_show_on_home_and_in_the_open_run_at_once(phone, gateway) -> None:
    pair(phone, gateway)
    live(phone, gateway)
    expect(hook(phone, "inbox.nothing-yet")).to_be_visible()

    gateway.publish("one")
    expect(hook(phone, "inbox.review-all")).to_have_count(1, timeout=SOON)

    phone.evaluate(f"location.hash = '#/run/{RUN}'")
    expect(hook(phone, "inbox.tile")).to_have_count(1)
    phone.wait_for_timeout(2_500)  # the change before this one is told and done with
    gateway.publish("two", colour=1)
    expect(hook(phone, "inbox.tile")).to_have_count(2, timeout=SOON)


def test_a_change_to_another_run_does_not_read_this_one_again(phone, gateway) -> None:
    gateway.publish("one")
    pair(phone, gateway)
    live(phone, gateway)
    phone.evaluate(f"location.hash = '#/run/{RUN}'")
    expect(hook(phone, "inbox.tile")).to_have_count(1)

    reads = gateway.requests.count(f"/api/runs/{RUN}")
    assert reads, "the path this test counts"
    gateway.publish("other", run_id="20261126_090000_other")
    phone.wait_for_timeout(SOON)
    assert gateway.requests.count(f"/api/runs/{RUN}") == reads


def test_the_queue_tab_shows_what_the_pc_sends_at_once(phone, gateway) -> None:
    publish_queue(gateway, snapshot())
    pair(phone, gateway, scopes=("review", "queue"))
    live(phone, gateway)
    phone.evaluate("location.hash = '#/queue'")
    expect(phone.locator("#view")).to_contain_text("row 2")

    publish_queue(gateway, snapshot(queued=[job(7, priority="normal")], queued_total=1))
    expect(phone.locator("#view")).to_contain_text("row 7", timeout=SOON)


def test_an_answer_from_the_pc_shows_on_the_waiting_screen_at_once(phone, gateway) -> None:
    item = gateway.publish("one")
    publish_catalog(gateway)
    pair(phone, gateway, scopes=("review", "queue"))
    live(phone, gateway)
    phone.evaluate(
        """async (item) => {
          const answer = await fetch("/api/actions", { method: "POST",
            headers: { "X-Review-Gateway": "1", "Content-Type": "application/json" },
            body: JSON.stringify({ ...item, action: "fix_face", params: { step: "prepare" },
                                   idempotency_key: "live-updates-test-0001" }) });
          if (!answer.ok) throw new Error(`${answer.status} ${await answer.text()}`);
        }""",
        item,
    )
    asked = gateway.requests.count("/api/requests")
    [record] = wait_for(lambda: gateway.outbox(), what="the request", page=phone)
    gateway.acknowledge(record["record_id"], "refused", reason_code="unknown_item")
    wait_for(
        lambda: gateway.requests.count("/api/requests") > asked,
        timeout=SOON / 1000,
        what="the requests to be read again",
        page=phone,
    )


# --- the timers -----------------------------------------------------------------------------------------------------


def test_the_timers_slow_down_while_the_stream_is_healthy(phone, gateway, monkeypatch) -> None:
    monkeypatch.setattr("review_gateway.event_routes.HEARTBEAT", 0.5)
    phone.clock.install()
    pair(phone, gateway)
    live(phone, gateway)

    def refreshes(milliseconds: int) -> int:
        before = gateway.requests.count("/api/sections")
        for _ in range(milliseconds // 10_000):
            phone.clock.run_for(10_000)
            phone.wait_for_timeout(700)  # real time, in which the heartbeat arrives
        return gateway.requests.count("/api/sections") - before

    assert refreshes(20_000) == 1, (
        "one ordinary refresh, for what changed before the stream was there"
    )
    assert refreshes(40_000) == 0
    assert refreshes(20_000) == 1, "the safety refresh"


@pytest.mark.parametrize(
    "answer",
    [BLOCKED, (404, {"content-type": "application/json"}, b"{}", 0), (200, {}, b"", 300)],
    ids=["refused", "an older gateway", "held back"],
)
def test_a_blocked_stream_leaves_the_timers_as_they_were(phone, gateway, answer) -> None:
    gateway.answers[EVENTS] = answer
    phone.clock.install()
    pair(phone, gateway)
    wait_for(lambda: EVENTS in gateway.requests, what="the stream to be asked for", page=phone)
    to_settings(phone)
    expect(hook(phone, "core.live")).to_have_text(label("core.live_off"))
    phone.evaluate("location.hash = '#/'")
    expect(hook(phone, "inbox.nothing-yet")).to_be_visible()

    gateway.publish("one")
    phone.wait_for_timeout(1_000)
    expect(hook(phone, "inbox.review-all")).to_have_count(0)
    phone.clock.run_for(20_000)
    expect(hook(phone, "inbox.review-all")).to_have_count(1)


def test_a_silent_stream_is_given_up_and_tried_again_with_growing_waits(
    phone, gateway, monkeypatch
) -> None:
    monkeypatch.setattr("review_gateway.event_routes.HEARTBEAT", 290.0)
    phone.clock.install()
    phone.add_init_script(TRIES)
    pair(phone, gateway)
    live(phone, gateway)
    to_settings(phone)
    gateway.answers[EVENTS] = BLOCKED  # the open stream goes on; the next one is refused
    for _ in range(90):
        phone.clock.run_for(1_000)
        phone.wait_for_timeout(20)  # real time, for the answer to arrive
    tries = phone.evaluate("window.tries")
    waits = [(later - earlier) / 1000 for earlier, later in zip(tries, tries[1:], strict=False)]
    expected = (47, 5, 15)  # 45 s without a sign of life and the first wait; then longer each time
    assert len(waits) == len(expected), waits
    assert all(
        wanted - 1 <= wait <= wanted + 3 for wanted, wait in zip(expected, waits, strict=True)
    ), waits
    expect(hook(phone, "core.live")).to_have_text(label("core.live_off"))

    del gateway.answers[EVENTS]
    phone.clock.run_for(60_000)
    expect(hook(phone, "core.live")).to_have_text(label("core.live_on"))


def test_the_stream_comes_back_after_the_gateway_was_away_and_tells_what_was_missed(
    phone, gateway
) -> None:
    pair(phone, gateway)
    live(phone, gateway)
    gateway.stop()
    to_settings(phone)
    expect(hook(phone, "core.live")).to_have_text(label("core.live_off"))
    gateway.publish("one")
    gateway.start()
    expect(hook(phone, "core.live")).to_have_text(label("core.live_on"), timeout=15_000)
    phone.evaluate("location.hash = '#/'")
    expect(hook(phone, "inbox.review-all")).to_have_count(1)


# --- when it is open ------------------------------------------------------------------------------------------------


def test_a_hidden_page_holds_no_stream(phone, gateway) -> None:
    pair(phone, gateway)
    live(phone, gateway)
    events = gateway.store.events
    assert events.streams == 1

    phone.evaluate(SEEN, True)
    wait_for(lambda: events.streams == 0, what="the stream to close", page=phone)
    gateway.publish("one")
    phone.evaluate(SEEN, False)
    expect(hook(phone, "inbox.review-all")).to_have_count(1, timeout=SOON)
    wait_for(lambda: events.streams == 1, what="the stream to open again", page=phone)


def test_the_stream_waits_for_pairing_and_ends_with_it(phone, gateway) -> None:
    phone.goto("/")
    expect(hook(phone, "pairing.code")).to_be_visible()
    phone.wait_for_timeout(500)
    assert EVENTS not in gateway.requests
    pair(phone, gateway)
    live(phone, gateway)

    [device] = gateway.store.devices()
    gateway.store.revoke_device(device["device_id"])
    expect(hook(phone, "pairing.code")).to_be_visible()
    assert gateway.store.events.streams == 0


def test_the_saved_app_s_worker_leaves_the_stream_alone(phone, gateway) -> None:
    pair(phone, gateway)
    phone.evaluate("navigator.serviceWorker.ready.then(() => true)")
    seen = []
    phone.on("response", lambda answer: answer.url.endswith(EVENTS) and seen.append(answer))
    phone.reload()  # now the worker controls the page
    assert phone.evaluate("Boolean(navigator.serviceWorker.controller)")
    live(phone, gateway)
    [answer] = seen
    assert not answer.from_service_worker
    kept = """async () => {
      const found = [];
      for (const name of await caches.keys()) {
        for (const request of await (await caches.open(name)).keys()) found.push(new URL(request.url).pathname);
      }
      return found;
    }"""
    paths = phone.evaluate(kept)
    assert paths and EVENTS not in paths


def test_deciding_quickly_does_not_read_the_run_again_for_every_decision(phone, gateway) -> None:
    for index in range(8):
        gateway.publish(f"pic{index}", colour=index)
    pair(phone, gateway)
    live(phone, gateway)
    phone.evaluate(f"location.hash = '#/triage/{RUN}'")
    ready(phone)
    before = gateway.requests.count(f"/api/runs/{RUN}")
    events = gateway.store.events
    for _ in range(20):  # ten seconds of changes, two a second
        events.raised("lists", f"run/{RUN}")
        phone.wait_for_timeout(500)
    assert 2 <= gateway.requests.count(f"/api/runs/{RUN}") - before <= 5


# What each page asked for, kept across a reload.
ASKED = """const own = window.fetch;
window.fetch = (url, ...rest) => {
  const all = JSON.parse(sessionStorage.getItem("asked") || "[]");
  sessionStorage.setItem("asked", JSON.stringify([...all, [performance.timeOrigin, String(url)]]));
  return own(url, ...rest);
};"""


def test_a_page_on_its_way_out_asks_for_nothing(phone, gateway) -> None:
    """A reload ends the stream as well. The answers to the old page would be lost (a renewed cookie: PHONE-UX-28)."""
    phone.add_init_script(ASKED)
    pair(phone, gateway)
    live(phone, gateway)
    phone.wait_for_timeout(500)  # the screen's own requests

    def asked(page: float) -> list[str]:
        everything = phone.evaluate("JSON.parse(sessionStorage.getItem('asked'))")
        return [url for origin, url in everything if origin == page]

    old = phone.evaluate("performance.timeOrigin")
    before = asked(old)
    phone.reload()

    expect(hook(phone, "core.title")).to_have_text(label("core.review"))
    assert asked(old) == before


def test_an_unpaired_phone_stays_on_the_screen_it_opened(phone, gateway) -> None:
    """The refused stream says nothing new to a phone that was never let in: Settings and Repair work without pairing."""
    phone.goto("/")
    expect(hook(phone, "pairing.pair")).to_be_visible()
    to_settings(phone)
    expect(hook(phone, "core.repair")).to_be_visible()

    with phone.expect_response("**/api/events"):
        phone.evaluate("location.hash = '#/kit'")

    phone.wait_for_timeout(500)  # whatever the refusal leads to
    expect(hook(phone, "pairing.pair")).to_have_count(0)
    expect(hook(phone, "core.title")).to_have_text(label("core.kit_page"))
