"""CLIP-REVIEW CR-2: the clip screen's pure rating logic (``core/clipratings.js``) run under Node, with no browser. Skipped
where Node is not installed; the browser journeys are in ``tests/phone_e2e/test_clip_review.py``."""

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
        f"import * as r from {json.dumps((STATIC / 'core' / 'clipratings.js').as_uri())};\n"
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


def test_a_tap_goes_round_unset_each_value_and_unset_again() -> None:
    found = run(
        """
        const walk = (category) => {
          const seen = []; let value;
          for (let i = 0; i < category.values.length + 1; i++) { value = r.cycle(category, value); seen.push(value ?? null); }
          return seen;
        };
        return r.CATEGORIES.map((category) => [category.id, walk(category)]);
        """
    )
    assert found == [
        ["motion", ["good", "bad", None]],
        ["action", ["yes", "partly", "no", None]],
        ["prompt", ["good", "bad", None]],
        ["identity", ["good", "bad", None]],
    ]


def test_same_person_is_asked_only_of_a_clip_made_from_a_source_image() -> None:
    found = run(
        """
        const ids = (item) => r.categoriesFor(item).map((c) => c.id);
        return [
          ids({ info: { source_image: true } }),
          ids({ info: {} }),
          ids({}),
          ids({ info: { source_image: "true" } }),
        ];
        """
    )
    every = ["motion", "action", "prompt", "identity"]
    assert found == [every, every[:3], every[:3], every[:3]]


def test_a_plain_keep_sends_nothing_new_and_only_what_was_set_is_sent() -> None:
    found = run(
        """
        const withSource = { info: { source_image: true } };
        return [
          r.wireOf({}, withSource) ?? null,
          r.wireOf(undefined, withSource) ?? null,
          r.wireOf({ motion: "good", action: "partly" }, withSource),
          r.wireOf({ motion: "bad", identity: "good" }, {}),
          r.wireOf({ motion: "excellent", action: "maybe" }, withSource) ?? null,
        ];
        """
    )
    assert found == [
        None,
        None,
        {"v": 1, "motion": "good", "action": "partly"},
        {"v": 1, "motion": "bad"},  # no source image: Same person is not sent
        None,
    ]


def test_a_bad_rating_that_stands_for_a_reason_needs_no_reason_row() -> None:
    found = run(
        """
        const withSource = { info: { source_image: true } };
        return [
          r.derivesReason({ motion: "bad" }, {}),
          r.derivesReason({ prompt: "bad" }, {}),
          r.derivesReason({ identity: "bad" }, withSource),
          r.derivesReason({ identity: "bad" }, {}),
          r.derivesReason({ action: "no" }, withSource),
          r.derivesReason({ motion: "good" }, withSource),
          r.derivesReason({}, withSource),
        ];
        """
    )
    assert found == [True, True, True, False, False, False, False]


def test_the_chips_and_the_not_saved_list_say_what_was_rated() -> None:
    found = run(
        """
        const [motion, action] = r.CATEGORIES;
        return [
          r.chipText(motion, undefined), r.chipText(motion, "good"), r.chipText(motion, "bad"),
          r.chipText(action, "yes"), r.chipText(action, "partly"), r.chipText(action, "no"),
          r.ratingsText({ v: 1, motion: "good", action: "partly" }),
          r.ratingsText({ v: 1 }),
          r.ratingsText(undefined),
          r.ratingsFrom({ motion: "bad", action: "never", identity: "good" }, {}),
        ];
        """
    )
    assert found == [
        "Motion: not set",
        "Motion: good",
        "Motion: bad",
        "Action: yes",
        "Action: partly",
        "Action: no",
        "Motion good · Action partly",
        "",
        "",
        {"motion": "bad"},
    ]


def test_the_later_of_the_phones_and_the_pcs_rating_stands() -> None:
    found = run(
        """
        const at = (minute) => `2026-03-01T12:0${minute}:00.000Z`;
        const phone = (more) => ({ decision: { clip_review: { v: 1, motion: "good" } }, decided_at: at(2), ...more });
        const pc = (minute, ratings = { motion: "bad" }) => ({ ratings, rated_at: at(minute) });
        return [
          r.standing({}, undefined), r.standing({}, pc(1)), r.standing(phone(), undefined),
          r.standing(phone(), pc(1)), r.standing(phone(), pc(3)), r.standing(phone(), pc(3, {})),
          r.standing(phone({ state: "unsent" }), pc(3)), r.standing(phone({ state: "rejected" }), pc(3)),
        ].map(({ own, ratings }) => [own, ratings.motion ?? null]);
        """
    )
    assert found == [
        [False, None],
        [False, "bad"],
        [True, "good"],
        [True, "good"],
        [False, "bad"],
        [False, None],
        [True, "good"],
        [True, "good"],
    ]
    assert run(
        'return [r.sameRatings({}, {}), r.sameRatings({ motion: "good" }, {}), r.sameRatings({ motion: "good" }, { motion: "good" })];'
    ) == [True, False, True]
