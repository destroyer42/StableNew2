"""Temporary: catches the stuck update on hosted CI and says what each worker is doing."""

import json
import os
import re
import subprocess
import sys
import time

import pytest

from tests.phone_e2e.harness import decisions, pair, ready
from tests.phone_e2e.test_installable import NEXT_COMMIT, UPDATE, next_version, page_version, saved

KIND = os.environ.get("PROBE", "natural-0")
WATCH = """async () => {
  const r = await navigator.serviceWorker.getRegistration();
  const t0 = Date.now();
  window.__log = [];
  const say = (what) => { window.__log.push([Date.now() - t0, what]); };
  for (const [n, w] of [["active", r.active], ["waiting", r.waiting]])
    w?.addEventListener("statechange", () => say(n + ":" + w.state));
  navigator.serviceWorker.addEventListener("controllerchange", () => say("controllerchange"));
  document.querySelector("#update button").addEventListener("click", () => say("click"), true);
  return [r.active?.state, r.waiting?.state, r.installing?.state];
}"""
STATE = """async () => {
  const r = await navigator.serviceWorker.getRegistration();
  const ask = (w) => w && new Promise((done) => {
    const c = new MessageChannel(); const t = Date.now();
    c.port1.onmessage = (e) => done([w.state, e.data.version, Date.now() - t]);
    setTimeout(() => done([w.state, "no answer"]), 3000);
    w.postMessage({ type: "VERSION" }, [c.port2]);
  });
  return { log: window.__log, active: await ask(r.active), waiting: await ask(r.waiting), installing: r.installing?.state };
}"""


def setup(phone, gateway, tmp_path):
    gateway.publish("one")
    gateway.publish("two", colour=1)
    pair(phone, gateway)
    saved(phone)
    tree, new = next_version(tmp_path)
    events = []
    cdp = phone.context.new_cdp_session(phone)
    cdp.on(
        "ServiceWorker.workerVersionUpdated",
        lambda e: events.extend(
            (round(time.time() % 1000, 2), v["versionId"], v["status"], v["runningStatus"])
            for v in e["versions"]
        ),
    )
    cdp.send("ServiceWorker.enable")
    gateway.deploy(tree, NEXT_COMMIT)
    assert phone.evaluate(UPDATE) == "installed"
    phone.locator("#update").get_by_role("button", name="Reload").wait_for()
    phone.reload()
    phone.locator("#update").get_by_role("button", name="Reload").wait_for()
    return new, events


def tap(phone):
    print("before", phone.evaluate(WATCH), round(time.time() % 1000, 2))
    phone.locator("#update").get_by_role("button", name="Reload").click()


def took(phone, new, limit):
    began = time.time()
    while time.time() - began < limit:
        try:
            if page_version(phone) == new:
                return round(time.time() - began, 2)
        except Exception as error:  # noqa: BLE001 - navigating
            print("  reading:", str(error)[:80])
        phone.wait_for_timeout(100)
    return None


def explain(phone, gateway, new, events):
    print("STUCK", json.dumps(phone.evaluate(STATE)))
    print("  events", events)
    print("  requests", gateway.requests[-25:])
    again = "async () => (await navigator.serviceWorker.getRegistration()).waiting?.postMessage({type: 'SKIP_WAITING'})"
    phone.evaluate(again)
    print("  after a second SKIP_WAITING:", took(phone, new, 15))
    if page_version(phone) != new:
        print("  state", json.dumps(phone.evaluate(STATE)))
        print("  in the end:", took(phone, new, 360), events[-6:])


@pytest.mark.skipif(not KIND.startswith("natural"), reason="other job")
def test_natural(browser, phone_device, tmp_path):
    from tests.phone_e2e.harness import TestGateway

    burners = int(re.search(r"\d+", KIND).group())
    procs = [subprocess.Popen([sys.executable, "-c", "while 1: pass"]) for _ in range(burners)]
    stuck, done, began = 0, 0, time.time()
    try:
        while time.time() - began < 1000 and stuck < 3:
            root = tmp_path / str(done)
            root.mkdir()
            gateway = TestGateway(root / "gateway")
            context = browser.new_context(**phone_device, base_url=gateway.url)
            context.set_default_timeout(15_000)
            context.add_init_script("delete window.ServiceWorkerRegistration?.prototype.sync")
            phone = context.new_page()
            try:
                new, events = setup(phone, gateway, root)
                phone.get_by_role("button", name="Review all (2)").click()
                ready(phone)
                phone.get_by_role("button", name="Keep", exact=True).click()
                tap(phone)
                seconds = took(phone, new, 12)
                print(done, "took", seconds, "decisions", len(decisions(gateway.outbox())))
                if seconds is None:
                    stuck += 1
                    explain(phone, gateway, new, events)
            finally:
                context.close()
                gateway.close()
            done += 1
    finally:
        for proc in procs:
            proc.kill()
    print(f"RESULT {KIND}: {stuck} stuck of {done}")


@pytest.mark.skipif(KIND != "forced", reason="other job")
@pytest.mark.parametrize("hold", ["none", "ahead", "picture"])
def test_forced(phone, gateway, tmp_path, hold):
    new, events = setup(phone, gateway, tmp_path)
    picture = "/media/one/" + "a" * 64 + "/preview"
    inner = gateway._app

    async def slow(scope, receive, send):
        import asyncio

        if scope["type"] == "http" and scope["path"] == picture:
            print("  the picture is asked for")
            await asyncio.sleep(90)
        await inner(scope, receive, send)

    gateway.stop()
    gateway._app = slow
    gateway.start()
    if hold == "ahead":
        phone.evaluate(
            "(url) => navigator.serviceWorker.controller.postMessage({type: 'MEDIA_AHEAD', urls: [url]},"
            " [new MessageChannel().port2])",
            picture,
        )
    if hold == "picture":
        phone.evaluate("(url) => { const i = new Image(); i.src = url; window.__i = i; }", picture)
    phone.wait_for_timeout(500)
    tap(phone)
    seconds = took(phone, new, 12)
    print(f"FORCED {hold}: took {seconds}")
    if seconds is None:
        explain(phone, gateway, new, events)
