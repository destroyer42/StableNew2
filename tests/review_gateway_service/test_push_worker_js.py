"""PHONE-NOTIFY: the service worker's words and taps (``static/sw-push.js``) run under Node against a fake worker scope.
Skipped where Node is not installed; the browser journeys are in ``tests/phone_e2e/test_notifications.py``."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from review_gateway.push_sender import CODES

from tests.review_gateway_service.conftest import GATEWAY_ROOT

WORKER = GATEWAY_ROOT / "review_gateway" / "static" / "sw-push.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

SCOPE = """
import { readFileSync } from "node:fs";
const does = {}, shown = [], opened = [], told = [], focused = [];
let pages = [];
const page = (name, visibilityState) => ({
  visibilityState,
  postMessage: (message) => told.push([name, message]),
  focus: async () => focused.push(name),
});
const self = {
  addEventListener: (name, act) => (does[name] = act),
  registration: { showNotification: async (title, options) => shown.push({ title, ...options }) },
  clients: { matchAll: async () => pages, openWindow: async (url) => opened.push(url) },
};
new Function("self", "PREFIX", readFileSync(process.argv[2], "utf-8"))(self, "/s/v1/");
async function fire(name, event) {
  const waits = [];
  does[name]({ ...event, waitUntil: (promise) => waits.push(promise) });
  await Promise.all(waits);
}
const push = (code) => fire("push", { data: code === null ? null : { text: () => code } });
const tap = async (hash) => {
  let closed = false;
  await fire("notificationclick", { notification: { data: hash && { hash }, close: () => (closed = true) } });
  return closed;
};
"""


def run(tmp_path: Path, source: str):
    script = tmp_path / "case.mjs"
    script.write_text(
        f"{SCOPE}\nconsole.log(JSON.stringify(await (async () => {{ {source} }})()));\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [NODE, str(script), str(WORKER)],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_each_code_has_its_own_fixed_words_and_screen(tmp_path) -> None:
    codes = [code.decode() for code in CODES.values()]
    shown = run(
        tmp_path, f"for (const code of {json.dumps(codes)}) await push(code); return shown;"
    )
    screens = dict(zip(CODES, [one["data"]["hash"] for one in shown], strict=True))
    assert screens == {
        "needs_you": "#/rate",
        "run_finished": "#/",
        "job_trouble": "#/queue",
        "pc_offline": "#/queue",
        "queue_quiet": "#/queue",
        "morning_summary": "#/",
        "queue_paused": "#/queue",
    }
    assert len({one["title"] for one in shown}) == len({one["tag"] for one in shown}) == len(CODES)
    assert all(one["body"] and one["icon"] == "/s/v1/icons/icon-192.png" for one in shown)


@pytest.mark.parametrize("code", ["7x", "", "constructor", "a picture's name", None])
def test_an_unknown_code_shows_one_general_line_and_none_of_what_it_said(tmp_path, code) -> None:
    [shown] = run(tmp_path, f"await push({json.dumps(code)}); return shown;")
    assert shown["title"] == "StableNew Review" and shown["data"] == {"hash": "#/"}
    assert shown["tag"] == "rg-push-other"
    assert not code or code not in json.dumps(shown)


def test_a_tap_opens_the_app_or_moves_the_open_one(tmp_path) -> None:
    found = run(
        tmp_path,
        """
        const closed = await tap("#/queue");
        pages = [page("behind", "hidden"), page("seen", "visible")];
        await tap("#/rate");
        pages = [page("behind", "hidden")];
        await tap(null);
        return { closed, opened, told, focused };
        """,
    )
    assert found == {
        "closed": True,
        "opened": ["/#/queue"],
        "told": [
            ["seen", {"type": "OPEN_SCREEN", "hash": "#/rate"}],
            ["behind", {"type": "OPEN_SCREEN", "hash": "#/"}],
        ],
        "focused": ["seen", "behind"],
    }
