"""PHONE-START-HANG: ``core/api.js``, ``core/start.js``, ``core/prime.js`` and ``core/session.js`` run under Node, with
no browser: a read the gateway never answers ends as an offline error (so the screen shows "Try again" and the next one
asks again), the start-up call has its own shorter wait, and the grants are read again after a read that timed out.
Skipped where Node is not installed; the screens are in ``tests/phone_e2e/test_start_hang.py``.

Time is sped up: a timer of a second or more runs 100 times sooner, and the delay it was asked for is kept, so the
limits themselves are what the tests read."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

PAGE = """
const node = (tag) => ({
  tag, attrs: {}, dataset: {}, style: {}, classList: { add() {}, remove() {}, toggle() {} },
  append() {}, replaceChildren() {}, setAttribute(name, value) { this.attrs[name] = value; }, addEventListener() {},
});
globalThis.document = {
  createElement: node, getElementById: () => node("div"), querySelector: () => null, querySelectorAll: () => [],
  body: node("body"), addEventListener() {},
};
const store = new Map();
globalThis.localStorage = {
  getItem: (name) => (store.has(name) ? store.get(name) : null),
  setItem: (name, value) => store.set(name, value),
  removeItem: (name) => store.delete(name),
};

// Time: a long timer runs 100 times sooner; what it was asked for is kept.
const realSetTimeout = globalThis.setTimeout;
const asked = [];
globalThis.setTimeout = (fn, ms, ...rest) => {
  if (ms >= 1000) asked.push(ms);
  return realSetTimeout(fn, ms >= 1000 ? ms / 100 : ms, ...rest);
};
// "hung" when nothing came of the promise in time (real time).
const settles = (promise, ms = 4000) =>
  Promise.race([
    promise.then((value) => ({ value }), (error) => ({ error })),
    new Promise((resolve) => realSetTimeout(() => resolve("hung"), ms)),
  ]);

// The gateway: a path in ``silent`` never answers (it ends when the request is abandoned); the others answer as given.
const calls = [];
const answers = new Map();
const silent = new Set();
globalThis.fetch = (path, options = {}) => {
  calls.push({ path, method: options.method, signal: options.signal });
  const bare = path.split("?")[0];
  if (silent.has(bare)) {
    return new Promise((resolve, reject) =>
      options.signal?.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" }))),
    );
  }
  const body = answers.get(bare) ?? {};
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
};
const api = await import(%(api)s);
const prime = await import(%(prime)s);
const session = await import(%(session)s);
const start = await import(%(start)s);
"""


def run(source: str) -> dict:
    modules = {
        name: json.dumps((STATIC / "core" / f"{name}.js").as_uri())
        for name in ("api", "prime", "session", "start")
    }
    script = f"{PAGE % modules}\nconst out = await (async () => {{ {source} }})();\nconsole.log(JSON.stringify(out));\n"
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_read_nobody_answers_ends_as_an_offline_error() -> None:
    found = run(
        """
silent.add("/api/status");
const result = await settles(api.api("/api/status"));
return { hung: result === "hung", offline: result.error?.offline, status: result.error?.status ?? null,
         asked, signalled: Boolean(calls[0]?.signal) };
"""
    )
    assert found["hung"] is False
    assert found["offline"] is True
    assert (
        found["status"] is None
    )  # no answer is not a refusal: callers read "no status" as "offline"
    assert found["asked"] == [15000]  # api.READ_MS
    assert found["signalled"] is True


def test_a_read_the_gateway_holds_is_given_the_time_it_holds_it_and_a_post_has_no_limit() -> None:
    found = run(
        """
answers.set("/api/actions/abc", { state: "applied" });
await api.api("/api/actions/abc?wait=20");
const held = [...asked];
asked.length = 0;
await api.api("/api/actions", { a: 1 });
return { held, post: asked, postSignal: calls.at(-1).signal ?? null, method: calls.at(-1).method };
"""
    )
    assert found["held"] == [35000]
    assert found["post"] == []
    assert found["postSignal"] is None
    assert found["method"] == "POST"


def test_a_start_call_nobody_answers_stops_holding_the_reads_back() -> None:
    found = run(
        """
silent.add("/api/start");
answers.set("/api/sections", { sections: [{ id: "pipeline" }], version: "v1" });
const going = start.startUp(null);
// What the home screen does at once: it reads the sections, which wait for the start call while it is on its way.
const read = await settles(api.api("/api/sections?groups=1"));
const finished = await settles(going);
const shown = (result) => (result === "hung" ? "hung" : result.error ? "error" : result.value);
return { read: shown(read), going: shown(finished), startLimit: asked[0], startPath: calls[0].path.split("?")[0],
         sectionAsks: calls.filter((c) => c.path.startsWith("/api/sections")).length };
"""
    )
    assert found["read"] != "hung", (
        "a start call that never answers froze the reads that wait for it"
    )
    assert found["read"] == {"sections": [{"id": "pipeline"}], "version": "v1"}
    assert (
        found["going"] is False
    )  # not paired is LOST; any other failure leaves each read to ask for itself
    assert found["startPath"] == "/api/start"
    assert found["startLimit"] == 6000  # start.START_MS: shorter than a read's own limit
    assert found["sectionAsks"] == 1  # the read asked for itself


def test_the_grants_are_read_again_after_a_read_that_timed_out() -> None:
    found = run(
        """
silent.add("/api/session");
const first = await settles(session.loadScopes());
silent.delete("/api/session");
answers.set("/api/session", { scopes: ["review", "queue"] });
const second = await settles(session.loadScopes());
const asks = calls.filter((c) => c.path === "/api/session").length;
await session.loadScopes(); // held now: no third ask
const shown = (result) => (result === "hung" ? "hung" : result.value);
return { first: shown(first), second: shown(second), asks,
         after: calls.filter((c) => c.path === "/api/session").length, can: session.canQueue() };
"""
    )
    assert found["first"] == []
    assert found["second"] == ["review", "queue"]
    assert found["asks"] == 2
    assert found["after"] == 2
    assert found["can"] is True


def test_the_start_call_s_session_serves_every_reader_and_a_recent_one_is_asked_for() -> None:
    found = run(
        """
answers.set("/api/start", { session: { scopes: ["review"], label: "Phone", commit: "abc" } });
answers.set("/api/session", { scopes: ["review", "queue"], label: "Phone", commit: "def" });
const going = start.startUp(null);
const [scopes, held] = await Promise.all([session.loadScopes(), session.readSession()]);
await going;
const before = calls.filter((c) => c.path === "/api/session").length;
const direct = await api.api("/api/session"); // live.js: is this phone still paired? Never answered from what is held
const recent = await session.readSession(-1); // older than the caller allows: asked for again
return { scopes, commit: held.commit, before, direct: direct.commit, recent: recent.commit, can: session.canQueue() };
"""
    )
    assert found == {
        "scopes": ["review"],
        "commit": "abc",
        "before": 0,
        "direct": "def",
        "recent": "def",
        "can": True,
    }


def test_grants_the_phone_already_holds_are_used_and_not_asked_for_again() -> None:
    found = run(
        """
silent.add("/api/session");
session.setScopes(["review"]);
const result = await settles(session.loadScopes());
return { value: result === "hung" ? "hung" : result.value, asks: calls.length };
"""
    )
    assert found == {"value": ["review"], "asks": 0}
