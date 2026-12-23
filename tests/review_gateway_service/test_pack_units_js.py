"""REFPACK-PHONE-2: a pack row's units on the phone. The row's own units read as plain lines, the pickers offer a face
unit the reference folder and library pictures and a pose unit only the OpenPose library's, and the run's ``row_units``
name pictures by digest, never a file name or path. Run under Node against a small stand-in for the page."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.review_gateway_service.test_clip_frame_pages_js import NODE, PAGE, STATIC

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

BODY = {
    "pictures": [
        {"name": "ann.png", "digest": "a" * 64, "kind": "face"},
        {"name": "refpack_stand_yaw00.png", "digest": "b" * 64, "kind": "pose"},
        {"name": "wave.png", "digest": "c" * 64, "kind": "library"},
    ],
    "face": {"model": "ip-adapter-faceid-plusv2_sdxl", "weight": 0.8},
}


def run(source: str, *, body: dict | None = BODY):
    units = json.dumps((STATIC / "features" / "create" / "units.js").as_uri())
    keep = (
        f'store.set("rg.section.refpack", {json.dumps(json.dumps({"body": body, "revision": "r1"}))});'
        if body
        else ""
    )
    script = (
        f"{PAGE}\n{keep}\nconst page = await import({units});\n"
        f"const names = (nodes) => nodes.map((one) => one.attrs.value ?? one.value);\n"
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


def test_the_rows_own_units_read_as_lines() -> None:
    found = run(
        """
        const row = { units: [
          { type: "identity", model: "faceid", weight: 0.8, picture: "ann.png" },
          { type: "openpose", model: "openpose_sdxl", weight: 1, picture: "p.png" } ] };
        return [page.unitLines(row), page.unitLines({})];
        """
    )

    assert found == [
        ["Face reference · faceid · 0.8 · ann.png", "Pose · openpose_sdxl · 1 · p.png"],
        [],
    ]


def test_an_older_pc_without_the_section_offers_nothing() -> None:
    assert run("return [page.unitsOffered(), page.unitFields({}, {})];", body=None) == [False, None]


def test_the_run_names_pictures_by_digest_in_row_order() -> None:
    found = run(
        """
        return [page.unitsParam([1, 3], { 1: { face: "a".repeat(64) }, 2: { face: "x" }, 3: { pose: "b".repeat(64) } }),
                page.unitWords({ face: "a", pose: "b" }), page.unitWords({})];
        """
    )

    assert found == [
        [
            {"row": 1, "kind": "face", "picture": "a" * 64},
            {"row": 3, "kind": "pose", "picture": "b" * 64},
        ],
        "Face reference and Pose",
        "",
    ]


def test_each_picker_offers_only_its_own_kinds_and_reads_the_choice() -> None:
    found = run(
        """
        const fields = page.unitFields({ index: 1, units: [] }, { units: { 1: { face: "a".repeat(64) } }, values: {} });
        const selects = [];
        const walk = (one) => { if (one.tag === "select") selects.push(one); (one.children || []).forEach(walk); };
        walk(fields.node);
        const state = { units: {}, values: {} };
        const again = page.unitFields({ index: 1, units: [] }, state);
        again.keep();
        return [selects.map((s) => s.children.map((o) => o.attrs.value ?? o.value ?? "")), fields.problem(), state.units];
        """
    )

    assert found[0] == [["", "a" * 64, "c" * 64], ["", "b" * 64, "c" * 64]]
    assert found[1:] == ["", {}]


def test_a_face_model_and_its_numbers_go_with_the_face_entry_only() -> None:
    found = run(
        """
        const units = { 2: { face: "a", pose: "b", model: "m", values: { weight: 0.5 } } };
        return [page.unitsParam([2], units), page.unitWords(units[2])];
        """
    )

    assert found == [
        [
            {"row": 2, "kind": "face", "picture": "a", "model": "m", "values": {"weight": 0.5}},
            {"row": 2, "kind": "pose", "picture": "b"},
        ],
        "Face reference and Pose",
    ]
