"""The phone page's kept words (core/drafts.js) run under Node with a stand-in storage and page: what comes back after a
reload, what is forgotten, and a phone whose storage is full, blocked or missing. Skipped where Node is not installed;
the browser journeys are in ``tests/phone_e2e``."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

# ``storage``: "ok", "full" (every write throws), "blocked" (every call throws) or "none" (no storage object at all).
STUBS = """
const node = () => ({ dataset: {}, classList: { add() {}, remove() {} }, children: [], listeners: {},
  append(...more) { this.children.push(...more); }, setAttribute() {}, replaceChildren() {}, remove() { this.gone = true; },
  addEventListener(name, run) { this.listeners[name] = run; }, contains: () => false, querySelector: () => null });
const anything = { getElementById: () => node(), createElement: node, addEventListener() {}, querySelector: () => null,
  body: node(), documentElement: node() };
globalThis.document = anything;
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }) };
globalThis.MutationObserver = class { observe() {} };
const kept = {};
const fail = () => { throw new Error("QuotaExceededError"); };
const storage = (mode) => Object.defineProperties(kept, {
  getItem: { value: (k) => (mode === "blocked" ? fail() : kept[k] ?? null), configurable: true },
  setItem: { value: (k, v) => (mode === "ok" ? (kept[k] = String(v)) : fail()), configurable: true },
  removeItem: { value: (k) => (mode === "blocked" ? fail() : delete kept[k]), configurable: true },
});
if (MODE !== "none") globalThis.localStorage = storage(MODE);
const box = (value = "") => Object.assign(new EventTarget(), { value });
const type = (input, words) => { input.value = words; input.dispatchEvent(new Event("input")); };
"""


def run(source: str, mode: str = "ok"):
    core = {
        name: json.dumps((STATIC / "core" / f"{name}.js").as_uri()) for name in ("drafts", "bus")
    }
    script = (
        f"const MODE = {json.dumps(mode)};\n{STUBS}\n"
        f"const drafts = await import({core['drafts']});\n"
        f"const {{ bus }} = await import({core['bus']});\n"
        f"const out = await (async () => {{ {source} }})();\nconsole.log(JSON.stringify(out));\nprocess.exit(0);\n"
    )
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_words_typed_are_there_for_a_new_page_and_start_over_forgets_them() -> None:
    found = run(
        """
        const first = box("as it was");
        const opened = drafts.keepText("a", { words: first });
        type(first, "typed");
        const again = box("as it was");
        const reopened = drafts.keepText("a", { words: again });
        const back = again.value;
        const line = reopened.line;
        const reset = line.children[1];
        reset.listeners.click();
        return { quiet: opened.line, hook: line.dataset.hook, back, after: again.value, saved: drafts.savedText("a") ?? null,
                 gone: line.gone, line: reopened.line };
        """
    )
    assert found == {
        "quiet": None,
        "hook": "core.draft-back",
        "back": "typed",
        "after": "as it was",
        "saved": None,
        "gone": True,
        "line": None,
    }


def test_words_put_back_as_they_were_leave_nothing() -> None:
    found = run(
        """
        const input = box("base");
        drafts.keepText("a", { words: input });
        type(input, "other");
        const during = drafts.savedText("a");
        type(input, "base");
        return [during, drafts.savedText("a") ?? null];
        """
    )
    assert found == [{"words": "other"}, None]


def test_a_draft_older_than_seven_days_is_gone_and_only_the_newest_twenty_are_kept() -> None:
    found = run(
        """
        const day = 24 * 60 * 60 * 1000;
        kept["rg.section.drafts"] = JSON.stringify([
          { id: "old", at: Date.now() - 8 * day, text: { w: "x" } },
          { id: "young", at: Date.now() - 6 * day, text: { w: "y" } },
        ]);
        const aged = [drafts.savedText("old") ?? null, drafts.savedText("young").w];
        for (let i = 0; i < 25; i += 1) drafts.saveText(`n${i}`, { w: String(i) });
        const ids = JSON.parse(kept["rg.section.drafts"]).map((one) => one.id);
        return [aged, ids.length, ids[0], ids.at(-1)];
        """
    )
    assert found == [[None, "y"], 20, "n5", "n24"]


def test_a_gone_item_and_a_taken_request_and_a_lost_pairing_forget() -> None:
    found = run(
        """
        const one = { library_id: "one", run_id: "r", output_index: 0 }, two = { ...one, library_id: "two" };
        const ids = [drafts.draftId(one, "rework"), `${drafts.draftId(one, "prompt_edit")}#rework`,
                     drafts.draftId(two, "rework"), drafts.batchId("tweak", [one, two]), "say"];
        ids.forEach((id) => drafts.saveText(id, { w: "x" }));
        const left = () => ids.map((id) => Boolean(drafts.savedText(id)));
        drafts.dropItemDrafts(one);
        const gone = left();
        bus.emit("flow:admitted", { items: [two, one], action: "tweak" });
        const admitted = left();
        bus.emit("flow:admitted", { items: [two], action: "rework" });
        const taken = left();
        bus.emit("session:lost");
        return { gone, admitted, taken, lost: left(),
                 same: drafts.batchId("tweak", [two, one]) === ids[3], stored: kept["rg.section.drafts"] ?? null };
        """
    )
    assert found == {
        "gone": [False, False, True, True, True],
        "admitted": [False, False, True, False, True],
        "taken": [False, False, False, False, True],
        "lost": [False] * 5,
        "same": True,
        "stored": None,
    }


@pytest.mark.parametrize("mode", ["full", "blocked", "none"])
def test_a_phone_that_cannot_keep_words_still_takes_them(mode: str) -> None:
    found = run(
        """
        const input = box("base");
        const opened = drafts.keepText("a", { words: input });
        type(input, "typed");
        drafts.dropDraft("a");
        drafts.dropItemDrafts({ library_id: "one" });
        bus.emit("session:lost");
        return [input.value, opened.line, drafts.savedText("a") ?? null];
        """,
        mode,
    )
    assert found == ["typed", None, None]
