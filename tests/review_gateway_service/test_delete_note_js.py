"""A Delete's reason can be typed as well as tapped (owner, 2026-12-11): what ``core/lists.js`` draws and sends for it, run
under Node against a small stand-in for the page. Skipped where Node is not installed; the browser journeys are in
``tests/phone_e2e/test_delete_note.py``."""

from __future__ import annotations

import pytest

from src.review.review_lists import default_lists
from tests.review_gateway_service.test_clip_frame_pages_js import NODE, run

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

MEMBERS = 'const of = (choices) => lists.membersFor({ body: BODY, revision: "r1" }, choices);\n'


def members(source: str, **options):
    return run(MEMBERS + source, **options)


def test_typed_text_is_a_reason_alone_or_with_the_tapped_ones() -> None:
    found = members(
        """
        return [
          of({ verdict: "delete", note: "  extra finger " }),
          of({ verdict: "delete", reasons: ["hands"], note: "extra finger" }),
          of({ verdict: "delete", reasons: ["hands"] }),
          of({ verdict: "delete", note: "   " }),
          of({ verdict: "delete", note: "x".repeat(250) }).note.length,
        ];
        """
    )

    assert found == [
        {"reasons": ["other"], "note": "extra finger", "lists_revision": "r1"},
        {"reasons": ["hands", "other"], "note": "extra finger", "lists_revision": "r1"},
        {"reasons": ["hands"], "lists_revision": "r1"},
        {},
        200,
    ]


def test_a_record_sent_again_does_not_say_other_twice() -> None:
    again = members(
        'return of({ verdict: "keep", reasons: ["hands", "other"], note: "soft", lane: { id: "rework" } });'
    )

    assert again == {
        "reasons": ["hands", "other"],
        "note": "soft",
        "lane": {"id": "rework"},
        "lists_revision": "r1",
    }


def test_the_text_is_sent_even_where_the_pc_has_no_other_reason() -> None:
    body = default_lists().body()[0]
    retired = {
        **body,
        "reasons": [{**r, "retired": True} if r["id"] == "other" else r for r in body["reasons"]],
    }

    assert members('return of({ verdict: "delete", note: "soft" });', lists=retired) == {
        "note": "soft",
        "lists_revision": "r1",
    }


DRAWN = """
const state = { verdict: VERDICT, reasons: [], note: "soft", lane: null, why: false };
const calls = [];
const options = { change: () => calls.push("change"), noted: () => calls.push("noted") };
const nodes = lists.choiceNodes({ body: BODY, revision: "r1" }, "image", state, options);
const line = nodes.find((one) => one.className === "note-line");
const chips = nodes.filter((one) => one.className === "chips").flatMap((one) => one.children.map((c) => c.attrs["data-chip"]));
"""


def test_a_delete_shows_the_text_beside_its_chips_and_typing_does_not_draw_them_again() -> None:
    found = run(
        'const VERDICT = "delete";'
        + DRAWN
        + """
        const input = line.children[0];
        const first = input.value;
        input.value = "soft face";
        input.listeners.input();
        let closed = 0;
        input.blur = () => (closed += 1);
        input.listeners.keydown({ key: "a" });
        input.listeners.keydown({ key: "Enter" });
        const typed = [...calls];
        nodes.at(-1).children[0].listeners.click();
        return { first, note: state.note, typed, closed, calls, chips, only: line.children.length };
        """
    )

    assert found["first"] == "soft", "what was typed is still there after a chip is tapped"
    assert found["note"] == "soft face"
    assert found["typed"] == ["noted"] and found["closed"] == 1
    assert found["calls"] == ["noted", "change"]
    assert found["only"] == 1  # no button: every letter is kept as it is typed
    assert "hands" in found["chips"] and "other" not in found["chips"]


def test_a_keep_has_no_text() -> None:
    assert run('const VERDICT = "keep";' + DRAWN + "return line === undefined;") is True
