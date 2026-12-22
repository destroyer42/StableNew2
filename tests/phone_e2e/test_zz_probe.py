"""Temporary: catches the stuck update on hosted CI and says what each worker is doing."""

import json
import os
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
  let muted = false;
  document.querySelector("#update button").addEventListener("click", () => { say("click"); muted = MUTE; }, true);
  const post = ServiceWorker.prototype.postMessage;
  ServiceWorker.prototype.postMessage = function (data, ...rest) {
    say((muted && data.type !== "SKIP_WAITING" ? "dropped " : "post ") + data.type + " to " + this.state);
    if (!muted || data.type === "SKIP_WAITING") return post.call(this, data, ...rest);
  };
  new PerformanceObserver((list) => list.getEntries().forEach((e) =>
    say("got " + new URL(e.name).pathname.slice(0, 60) + " by " + e.initiatorType))).observe({ type: "resource" });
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


def tap(phone, mute=False):
    print(
        "before",
        phone.evaluate(WATCH.replace("MUTE", str(mute).lower())),
        round(time.time() % 1000, 2),
    )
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


RECOVER = {
    "reload": "() => { location.reload(); }",
    "unregister": "async () => { const r = await navigator.serviceWorker.getRegistration(); await r.unregister(); location.reload(); }",
}
VERDICT = """async () => {
  const r = await navigator.serviceWorker.getRegistration();
  return [document.querySelector('meta[name="rg-version"]').content, navigator.serviceWorker.controller?.state,
    r?.active?.state, r?.waiting?.state, r?.installing?.state, document.querySelector("#update")?.hidden,
    (await caches.keys()).filter((n) => n.startsWith("rg-shell"))];
}"""


def recover(phone, gateway, new, events, how):
    print("STUCK", json.dumps(phone.evaluate("() => window.__log")))
    print("  events", events[-8:])
    phone.evaluate(RECOVER[how])
    print(f"  RECOVERY {how}:", took(phone, new, 12))
    phone.wait_for_timeout(4000)
    print("  VERDICT", how, "new is", new, json.dumps(phone.evaluate(VERDICT)))


@pytest.mark.skipif("-" not in KIND, reason="other job")
def test_variant(browser, phone_device, tmp_path):
    from tests.phone_e2e.harness import TestGateway

    variant, how = KIND.split("-")
    procs = [
        subprocess.Popen([sys.executable, "-c", "while 1: pass"])
        for _ in range(3 if how == "busy" else 0)
    ]
    stuck, done, began = 0, 0, time.time()
    try:
        while time.time() - began < 420 and done < 15:
            root = tmp_path / str(done)
            root.mkdir()
            gateway = TestGateway(root / "gateway")
            context = browser.new_context(**phone_device, base_url=gateway.url)
            context.set_default_timeout(15_000)
            context.add_init_script("delete window.ServiceWorkerRegistration?.prototype.sync")
            phone = context.new_page()
            try:
                new, events = setup(phone, gateway, root)
                if variant != "idle":
                    phone.get_by_role("button", name="Review all (2)").click()
                    ready(phone)
                if variant in ("held", "mute"):
                    phone.get_by_role("button", name="Keep", exact=True).click()
                if variant == "idle":
                    phone.wait_for_timeout(3000)
                tap(phone, variant == "mute")
                seconds = took(phone, new, 10)
                print(
                    done,
                    "took",
                    seconds,
                    "recovered" if "/sw.js" in gateway.requests[-90:] else "",
                    "decisions",
                    len(decisions(gateway.outbox())),
                )
                if seconds is None:
                    stuck += 1
                    print("STUCK", phone.evaluate("() => window.__log"), events[-6:])
            finally:
                context.close()
                gateway.close()
            done += 1
    finally:
        for proc in procs:
            proc.kill()
    print(f"RESULT {KIND}: {stuck} stuck of {done}")


@pytest.mark.skipif(KIND != "forced", reason="other job")
@pytest.mark.parametrize("how", list(RECOVER))
def test_forced(phone, gateway, tmp_path, how):
    new, events = setup(phone, gateway, tmp_path)
    picture = "/media/one/" + "a" * 64 + "/preview"
    gateway.answers[picture] = (200, {"Content-Type": "image/png"}, b"x", 60)
    phone.evaluate("(url) => { const i = new Image(); i.src = url; window.__i = i; }", picture)
    phone.wait_for_timeout(500)
    tap(phone)
    print("FORCED took", took(phone, new, 8))
    recover(phone, gateway, new, events, how)
