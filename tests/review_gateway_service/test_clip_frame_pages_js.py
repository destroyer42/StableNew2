"""CLIP-REVIEW CR-4: the phone page's Frame and Again logic run under Node, with no browser: what a Frame request sends
and how a refusal is worded (``core/clipframe.js``), and how the lists offer "Make again" after a Delete
(``core/lists.js``, against a tiny stand-in for the page). Skipped where Node is not installed; the browser journeys are
in ``tests/phone_e2e/test_clip_dispositions.py``."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from src.app.phone_control import frame_still
from src.review.review_lists import default_lists
from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

#: Just enough page for ``core/dom.js`` to load and ``el`` to build nodes, and a storage the lists are kept in.
PAGE = """
const node = (tag) => ({
  tag, children: [], attrs: {}, listeners: {}, className: "", textContent: "", hidden: false, dataset: {},
  append(...nodes) { this.children.push(...nodes); },
  replaceChildren(...nodes) { this.children = nodes; },
  setAttribute(name, value) { this.attrs[name] = value; },
  addEventListener(name, listener) { this.listeners[name] = listener; },
  remove() {},
  content: { firstElementChild: { namespaceURI: "svg" } }, // index.html's #svg-seed
});
globalThis.document = { getElementById: () => node("div"), createElement: node, createElementNS: (_space, tag) => node(tag), body: node("body") };
const store = new Map();
globalThis.localStorage = {
  getItem: (name) => (store.has(name) ? store.get(name) : null),
  setItem: (name, value) => store.set(name, value),
  removeItem: (name) => store.delete(name),
};
const keep = (body) => store.set("rg.section.review_lists", JSON.stringify({ body, revision: "r1" }));
const texts = (nodes) => nodes.map((one) => one.textContent || one.children.map((c) => c.textContent));
"""


def run(source: str, *, lists: dict | None = None):
    body = lists if lists is not None else default_lists().body()[0]
    script = (
        f"{PAGE}\n"
        f"const frame = await import({json.dumps((STATIC / 'core' / 'clipframe.js').as_uri())});\n"
        f"const lists = await import({json.dumps((STATIC / 'core' / 'lists.js').as_uri())});\n"
        f"const BODY = {json.dumps(body)};\nkeep(BODY);\n"
        f"const out = await (async () => {{ {source} }})();\nconsole.log(JSON.stringify(out));\n"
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


def test_a_pick_sends_what_the_pc_takes_and_nothing_else() -> None:
    found = run(
        """
        return [
          frame.frameParams("last", 12),
          frame.frameParams("at", 0),
          frame.frameParams("at", 3),
          frame.frameParams("at", 1.23456),
          frame.frameParams("at", NaN),
          frame.frameParams("at", -0.1),
          frame.frameParams("at", 86401),
          frame.frameParams("at", "2"),
          frame.frameParams("at"),
          frame.frameParams("first", 1),
        ];
        """
    )
    assert found == [
        {"frame": "last"},  # a time goes with ``at`` only
        {"frame": "at", "time_s": 0},  # JavaScript sends a whole number as one
        {"frame": "at", "time_s": 3},
        {"frame": "at", "time_s": 1.235},
        None,
        None,
        None,
        None,
        None,
        None,
    ]


def test_every_code_the_pc_refuses_with_has_the_phones_words_and_no_other_does() -> None:
    found = run("return Object.keys(frame.REFUSALS);")

    assert (
        set(found) == frame_still.CODES
    )  # a code added on one side only would be shown as nothing


def test_a_refusal_is_worded_from_its_code_or_from_a_clip_that_changed() -> None:
    found = run(
        """
        const code = (value) => ({ state: "refused", receipt: { result: { use_frame: { code: value } } } });
        return [
          frame.frameRefusal(code("time_outside")),
          frame.frameRefusal(code("variable_frame_rate")),
          frame.frameRefusal(code("../../etc/passwd")),
          frame.frameRefusal({ reason_code: "digest_mismatch" }),
          frame.frameRefusal({ reason_code: "unknown_item" }),
          frame.frameRefusal({ reason_code: "queue_full" }),
          frame.frameRefusal(undefined),
        ];
        """
    )

    assert found[0].startswith("That time is outside the clip.")
    assert "Use the last frame" in found[1]
    assert found[2:3] == [""]  # the PC's own words are never shown
    assert found[3] == found[4] == "The clip changed on the PC."
    assert found[5:] == ["", ""]


def test_the_saved_sheet_says_which_frame_and_where_it_came_from() -> None:
    found = run(
        """
        const saved = { status: "saved", frame: 4, frames: 10, seconds: 0.4, source: "decoded", width: 64, height: 48 };
        return [
          frame.savedLines(saved),
          frame.savedLines({ ...saved, status: "existing", source: "recorded", width: 0 }),
          frame.thisFrameText(1.234),
          frame.thisFrameText(NaN),
        ];
        """
    )

    decoded, existing, here, nowhere = found
    assert decoded[0] == "Kept as a new picture on the PC."
    assert decoded[1] == "Frame 4 of 10, at 0.40 s, decoded from the video. 64 × 48."
    assert "The clip is not changed" in decoded[2]
    assert existing[0] == "This frame was already kept. Nothing new was written."
    assert existing[1] == "Frame 4 of 10, at 0.40 s, from the frames the job saved."
    assert (here, nowhere) == ("This frame · 1.23 s", "This frame")


def test_frame_is_offered_only_where_the_pcs_lists_claim_it() -> None:
    found = run(
        """
        return [
          frame.frameClaimed({ body: { use_frame: true } }),
          frame.frameClaimed({ body: {} }),
          frame.frameClaimed({ body: { use_frame: "yes" } }),
          frame.frameClaimed(null),
        ];
        """
    )

    assert found == [True, False, False, False]


def test_make_again_is_the_lanes_name_for_the_rescue_and_an_unknown_lane_keeps_its_label() -> None:
    found = run(
        """
        const view = { body: BODY, revision: "r1" };
        return [
          lists.rescueText(view, { lane: "again" }),
          lists.rescueText(view, { lane: "continue" }),
          lists.rescueText(view, { lane: "rework", action: "fix_hands" }),
          lists.laneOffered("again", "clip"),
          lists.laneOffered("again", "image"),
          lists.laneOffered("nowhere", "clip"),
        ];
        """
    )

    assert found == ["Make again", "Continue", "Fix hands", True, False, False]


def test_a_pc_without_the_again_lane_or_with_it_retired_is_offered_nothing() -> None:
    lists = default_lists().body()[0]
    older = {**lists, "lanes": [lane for lane in lists["lanes"] if lane["id"] != "again"]}
    retired = {
        **lists,
        "lanes": [{**lane, "retired": lane["id"] == "again"} for lane in lists["lanes"]],
    }

    assert run('return lists.laneOffered("again", "clip");', lists=older) is False
    assert run('return lists.laneOffered("again", "clip");', lists=retired) is False


DELETE = """
const state = { verdict: "delete", reasons: REASONS, note: "", lane: null, why: false };
const taken = [];
const options = { change: () => {}, rescue: (found) => taken.push(found), ...OPTIONS };
const nodes = lists.choiceNodes({ body: BODY, revision: "r1" }, MEDIA, state, options);
const rescue = nodes.find((one) => one.className === "rescue");
if (rescue) rescue.listeners.click();
return { nodes: nodes.length, rescue: rescue ? rescue.textContent : null, taken, groups: nodes.filter((one) => one.className === "chips").length };
"""


def delete(*, reasons=(), media="clip", options="{}") -> dict:
    source = (
        f"const REASONS = {json.dumps(list(reasons))}; const MEDIA = {json.dumps(media)}; const OPTIONS = {options};\n"
        + DELETE
    )
    return run(source)


def test_a_clip_delete_offers_make_again_when_the_caller_asks_for_it() -> None:
    found = delete(options='{ offer: { lane: "again" } }')

    assert found["rescue"] == "✚ Make again instead?"
    assert found["taken"] == [
        {"lane": "again"}
    ]  # the lane, with no action: it is only parked there
    assert found["groups"] == 1  # and the reasons are still asked


def test_a_clip_that_a_rating_explained_gets_the_rescue_and_no_reasons() -> None:
    found = delete(options='{ offer: { lane: "again" }, askWhy: false }')

    assert found["rescue"] == "✚ Make again instead?"
    assert found["nodes"] == 1 and found["groups"] == 0


def test_a_reasons_own_rescue_comes_before_the_offer() -> None:
    found = delete(reasons=["wrong_length"], options='{ offer: { lane: "again" } }')

    assert found["rescue"] == "✚ Continue instead?" and found["taken"] == [{"lane": "continue"}]


def test_nothing_is_offered_without_the_ask_a_pc_lane_or_a_clip() -> None:
    assert delete()["rescue"] is None
    assert delete(options='{ offer: { lane: "again" }, rescue: null }')["rescue"] is None
    assert delete(options='{ offer: { lane: "nowhere" } }')["rescue"] is None
    assert delete(media="image", options='{ offer: { lane: "again" } }')["rescue"] is None
    assert delete(options='{ offer: { lane: "again" }, askWhy: false, rescue: null }')["nodes"] == 0
