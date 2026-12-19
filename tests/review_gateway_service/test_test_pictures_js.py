"""LEARNED-FIX-1: what a Learned card offers, and what the phone does where the gateway cannot look pictures up,
run under Node against a small stand-in for the page. Skipped where Node is not installed."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.review_gateway_service.test_clip_frame_pages_js import NODE, PAGE, STATIC

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

CARD = {
    "id": "c1",
    "revision": "r1",
    "kind": "try",
    "title": "Try more steps",
    "will": "Test it prepares at most 16 pictures.",
    "evidence": "3 ratings",
    "evidence_class": "controlled",
    "why": [],
    "limitation": "Little to go on.",
    "acts": ["test", "not_now"],
    "test": {"model": "JuggernautXL", "model_key": "juggernautxl", "variable": "steps"},
}


def run(source: str):
    learned = json.dumps((STATIC / "features" / "learn" / "learned.js").as_uri())
    script = (
        f"{PAGE}\nconst page = await import({learned});\nconst CARD = {json.dumps(CARD)};\n"
        "const words = (node) => [node.textContent, ...(node.children || []).flatMap(words)].filter(Boolean);\n"
        "const answer = (status, body) => { globalThis.fetch = async (path) => {\n"
        "  asked.push(path); return { status, ok: status === 200, json: async () => body }; }; };\n"
        f"const asked = [];\nconst out = await (async () => {{ {source} }})();\nconsole.log(JSON.stringify(out));\n"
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


def test_a_card_offers_test_it_only_for_a_model_with_a_picture() -> None:
    with_one, without, unknown = run(
        """
        return [new Set(["juggernautxl"]), new Set(["other"]), null].map(
          (models) => words(page.cardView(CARD, "", models)));
        """
    )

    assert "Test it" in with_one
    assert not any("no picture" in line for line in with_one)
    assert "Test it" not in without
    assert "Not now" in without
    assert (
        "This phone has no picture made with JuggernautXL, so it cannot be tested here." in without
    )
    assert "Test it" in unknown


def test_one_request_answers_for_every_card() -> None:
    found = run(
        """
        answer(200, { models: ["juggernautxl"] });
        const models = await page.testedModels();
        return [[...models], asked];
        """
    )

    assert found == [["juggernautxl"], ["/api/test-pictures/models"]]


@pytest.mark.parametrize(
    "gateway",
    [
        'answer(404, { error: "not_found" })',  # an older gateway
        "answer(200, {})",
        'globalThis.fetch = async () => { throw new Error("offline"); }',
    ],
)
def test_a_lookup_that_cannot_be_made_is_no_error(gateway: str) -> None:
    found = run(
        f"""
        {gateway};
        return [await page.testedModels(), await page.storedPictures({{ limit: 30 }})];
        """
    )

    assert found == [None, None]


STARTS = [
    {"library_id": "lib-aaaaaaaa", "sha256": "a" * 64, "when": "18 Dec"},
    {"library_id": "lib-bbbbbbbb", "sha256": "b" * 64, "when": "17 Dec"},
]


def _with_starts(starts):
    return {**CARD, "test": {**CARD["test"], "starts": starts}}


def test_the_pcs_proven_starts_decide_whether_a_card_offers_test_it() -> None:
    offered, none_found, older = run(
        f"""
        const card = (starts) => ({{ ...CARD, test: {{ ...CARD.test, starts }} }});
        const models = new Set(["other"]); // the phone's own pictures do not matter once the PC has listed its own
        return [card({json.dumps(STARTS)}), card([]), CARD].map((one) => words(page.cardView(one, "", models)));
        """
    )

    assert "Test it" in offered
    assert "Test it" not in none_found
    assert any(
        "The PC has no finished picture made with JuggernautXL" in line for line in none_found
    )
    assert (
        "Test it" not in older
    )  # no list from an older PC: the phone's own pictures decide, and it has none


def test_pick_another_shows_the_next_proven_start_and_wraps() -> None:
    shown = run(
        f"""
        const starts = {json.dumps(STARTS)};
        const card = {{ ...CARD, test: {{ ...CARD.test, starts }} }};
        const find = (node, test) =>
          test(node) ? node : (node.children || []).map((child) => find(child, test)).find(Boolean);
        let index = 0;
        const tested = [];
        const draw = () => page.startNodes(card, starts, index, (next) => (index = next), (item) => tested.push(item));
        const picture = () => draw().map((node) => find(node, (n) => n.tag === "img")).find(Boolean).attrs.src;
        const press = (text) => draw().map((node) => find(node, (n) => n.textContent === text)).find(Boolean).listeners.click();
        const seen = [picture()];
        press("Pick another"); seen.push(picture());
        press("Pick another"); seen.push(picture());
        press("Test with this picture");
        return [seen, tested.map((item) => item.library_id), words(draw()[3])];
        """
    )

    seen, tested, position = shown
    assert "lib-aaaaaaaa" in seen[0]
    assert "lib-bbbbbbbb" in seen[1]
    assert "lib-aaaaaaaa" in seen[2]  # wraps to the first again
    assert tested == ["lib-aaaaaaaa"]
    assert position == ["Picture 1 of 2."]
