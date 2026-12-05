"""CLIP-REVIEW CR-3: the group view's pure logic (``core/clipgroup.js``, and the group a rating carries in
``core/clipratings.js``) run under Node, with no browser. Skipped where Node is not installed; the browser journey is in
``tests/phone_e2e/test_clip_groups.py``."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

GROUP = "0123456789abcdef"


def run(source: str):
    script = (
        f"import * as g from {json.dumps((STATIC / 'core' / 'clipgroup.js').as_uri())};\n"
        f"import * as r from {json.dumps((STATIC / 'core' / 'clipratings.js').as_uri())};\n"
        f"const GROUP = {json.dumps(GROUP)};\n"
        "const clip = (n, state = 'undecided', decision = null, of = 3) => ({\n"
        "  library_id: 'lib', sha256: 'sha' + n, kind: 'video', state, decision, created_at: '2026-12-0' + n,\n"
        "  clip_group: { group: GROUP, order: n, of, varies: 'Seed ' + n },\n"
        "});\n"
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


def test_only_a_video_with_a_well_formed_group_is_in_one() -> None:
    found = run(
        """
        return [
          g.groupId(clip(1)),
          g.groupId({ ...clip(1), kind: 'image' }),
          g.groupId({ ...clip(1), clip_group: { group: 'NOT-HEX', order: 1, of: 2 } }),
          g.groupId({ kind: 'video' }),
          g.groupId({ kind: 'video', clip_group: null }),
          g.groupRun(GROUP),
        ];
        """
    )
    assert found == [GROUP, "", "", "", "", f"clipgroup:{GROUP}"]


def test_the_members_come_in_the_pcs_order_whatever_the_gateway_sent() -> None:
    found = run(
        """
        const other = { ...clip(1), clip_group: { group: 'fedcba9876543210', order: 1, of: 2 } };
        const members = g.membersIn([clip(3), other, clip(1), clip(2), { kind: 'image' }], GROUP);
        return [members.map((m) => m.clip_group.order), g.sizeOf(members)];
        """
    )
    assert found == [[1, 2, 3], 3]


def test_the_size_is_what_the_pc_says_never_more_than_six() -> None:
    found = run(
        """
        return [
          g.sizeOf([clip(1, 'undecided', null, 2), clip(2, 'undecided', null, 2)]),
          g.sizeOf([clip(1, 'undecided', null, 5)]),
          g.sizeOf([clip(1, 'undecided', null, 9)]),
          g.sizeOf([clip(1)]),
        ];
        """
    )
    assert found == [2, 5, 6, 3]


def test_a_decided_member_is_not_to_decide_and_a_refused_one_is() -> None:
    kept = {"verdict": "keep", "favorite": False, "tags": []}
    found = run(
        f"""
        const kept = {json.dumps(kept)};
        const held = {{ verdict: 'hold', favorite: false, tags: [] }};
        return [
          g.isOpen(clip(1)),
          g.isOpen(clip(1, 'applied', kept)),
          g.isOpen(clip(1, 'unsent', kept)),
          g.isOpen(clip(1, 'refused', kept)),
          g.isOpen(clip(1, 'rejected', kept)),
          g.isOpen(clip(1, 'applied', held)),
        ];
        """
    )
    assert found == [True, False, False, True, True, True]


def test_the_state_of_a_member_says_what_became_of_its_decision() -> None:
    found = run(
        """
        const decision = (verdict, favorite = false) => ({ verdict, favorite, tags: [] });
        return [
          g.stateOf(clip(1)),
          g.stateOf(clip(1, 'unsent', decision('keep'))),
          g.stateOf(clip(1, 'pending', decision('delete'))),
          g.stateOf(clip(1, 'applied', decision('keep', true))),
          g.stateOf(clip(1, 'refused', decision('keep'))),
        ];
        """
    )
    assert found == [
        {"kind": "open", "progress": ""},
        {"kind": "kept", "progress": "sending"},
        {"kind": "deleted", "progress": "waiting"},
        {"kind": "favorite", "progress": "applied"},
        {"kind": "open", "progress": "refused"},
    ]


def test_one_best_a_mark_on_an_open_clip_until_a_decided_clip_is_the_best() -> None:
    found = run(
        """
        const a = clip(1), b = clip(2), c = clip(3);
        const members = [a, b, c];
        const ka = g.keyOf(a), kb = g.keyOf(b);
        const first = g.toggled(members, '', a); // marked
        const moved = g.toggled(members, first, b); // the one mark moves
        const off = g.toggled(members, kb, b); // marking it again takes it off
        // a is decided as the Best: no other clip can be marked, and a decided clip cannot be marked.
        const done = { ...a, state: 'applied', decision: { verdict: 'keep', favorite: false, tags: [], clip_review: { v: 1, best: true } } };
        const after = [done, b, c];
        return [
          first === ka, moved === kb, off === '',
          g.toggled(after, '', b), g.toggled(after, '', done),
          g.bestOf(after, '')?.decided, g.bestOf(members, kb)?.decided, g.bestOf(members, '') === null,
        ];
        """
    )
    assert found == [True, True, True, "", "", True, False, True]


def test_best_delete_rest_keeps_the_best_and_deletes_only_what_is_still_to_decide() -> None:
    found = run(
        """
        const kept = { verdict: 'keep', favorite: false, tags: [] };
        const a = clip(1), b = clip(2), c = clip(3, 'applied', kept), d = clip(4);
        const members = [a, b, c, d];
        const plan = g.restPlan(members, g.keyOf(b));
        return [
          plan.keep.clip_group.order,
          plan.drop.map((m) => m.clip_group.order), // c was decided earlier and stays as it is
          g.restPlan(members, '') === null,
          g.restPlan(members, g.keyOf(c)) === null, // a decided clip cannot be the Best
          g.REST_REASON,
        ];
        """
    )
    assert found == [2, [1, 4], True, True, "duplicate"]


def test_a_decision_says_its_group_its_size_and_whether_it_is_the_best() -> None:
    found = run(
        """
        const a = clip(1), b = clip(2), c = clip(3);
        const members = [a, b, c];
        const none = g.wireGroup(members, a, '');
        const on = g.wireGroup(members, a, g.keyOf(a));
        const other = g.wireGroup(members, b, g.keyOf(a));
        return [none, on, other, r.wireOf({}, a, none), r.wireOf({ motion: 'good' }, a, on), r.wireOf({}, a) ?? null];
        """
    )
    assert found == [
        {"id": GROUP, "size": 3},
        {"id": GROUP, "size": 3, "best": True},
        {"id": GROUP, "size": 3, "best": False},
        {"v": 1, "group": GROUP, "group_size": 3},
        {"v": 1, "motion": "good", "group": GROUP, "group_size": 3, "best": True},
        None,
    ]


def test_a_member_is_named_by_what_differs_or_by_its_place() -> None:
    found = run(
        """
        const plain = { ...clip(2), clip_group: { group: GROUP, order: 2, of: 3 } };
        return [g.labelOf(clip(1), 0), g.labelOf(plain, 1)];
        """
    )
    assert found == ["Seed 1", "Clip 2"]
