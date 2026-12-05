"""RECIPES-3 RC-4: the phone page's pure recipe logic (what an apply says, and how a changed recipe is worded) run under
Node, with no browser. Skipped where Node is not installed; the browser journeys are in ``tests/phone_e2e``."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")


def run(source: str):
    script = (
        f"import * as applied from {json.dumps((STATIC / 'core' / 'applied.js').as_uri())};\n"
        f"import * as conflict from {json.dumps((STATIC / 'features' / 'recipes' / 'conflict.js').as_uri())};\n"
        f"const out = (() => {{ {source} }})();\nconsole.log(JSON.stringify(out));\n"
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


def test_the_summary_is_the_desktops_sentence() -> None:
    found = run(
        """
        const r = applied.applyReport("Rain walk");
        r.fill("prompt"); r.fill("motion"); r.fill("duration_seconds", "5.1 s");
        r.skip("frame", "this form has no start frame");
        return applied.summary(r);
        """
    )
    assert found == (
        "Filled from “Rain walk”: prompt, motion words, length (5.1 s). "
        "Not applied: start from (this form has no start frame)."
    )


def test_a_key_nobody_looked_at_is_named_and_helpers_are_the_pickers() -> None:
    found = run(
        """
        const r = applied.applyReport("x");
        r.fill("prompt");
        r.rest({ prompt: "a", mystery_key: 1, helper_1: "a", helper_1_high: 0.5 });
        r.helpers({ filled: true, skipped: [{ key: "helper_2", label: "Helper 2", reason: "no" }] });
        return [r.filled.map((i) => i.key), r.skipped.map((i) => i.key), applied.details(r).map((d) => d.state + ":" + d.key)];
        """
    )
    assert found[0] == ["prompt", "helpers"]
    assert found[1] == ["mystery_key", "helper_2"]
    assert found[2] == [
        "filled:prompt",
        "filled:helpers",
        "skipped:mystery_key",
        "skipped:helper_2",
    ]


def test_nothing_filled_says_so_and_cut_and_nearest_work() -> None:
    found = run(
        """
        const r = applied.applyReport("Empty");
        r.skip("workflow_id", "engine gone");
        return [applied.summary(r), applied.cut("abcdef", 3), applied.cut("ab", 3), applied.nearest([2.1, 3.1, 5.1], 4.3), applied.nearest([], 1)];
        """
    )
    assert found[0] == "Nothing was filled from “Empty”. Not applied: engine (engine gone)."
    assert found[1] == ["abc", "cut to 3 characters"] and found[2] == ["ab", ""]
    assert found[3:] == [2, -1]


def test_a_copy_gets_a_name_no_recipe_has_and_a_change_names_its_fields() -> None:
    found = run(
        """
        const taken = new Set(["Rain walk copy", "Rain walk copy 2"]);
        const mine = { name: "A", values: { motion: "x", seed: 1 } };
        const theirs = { name: "B", values: { motion: "y", seed: 1, prompt: "p" } };
        const form = { settings: [{ key: "motion", label: "Motion words" }] };
        return [
          conflict.copyName("Rain walk", (n) => taken.has(n)),
          conflict.copyName("x".repeat(80), () => false).length,
          conflict.changedFields(mine, theirs, form),
          conflict.updatedLine({ source: "desktop", updated_at: "not a time" }),
          conflict.updatedLine({}),
        ];
        """
    )
    assert found[0] == "Rain walk copy 3"
    assert found[1] <= 60
    assert found[2] == ["Name", "Motion words", "prompt"]
    assert found[3] == "Updated from the desktop"
    assert found[4] == "Updated on the PC"
