"""VIDEO-10A-PHONE-2: the drag-video and mask pickers of Make a clip appear only for an engine whose ``supports`` says
``clip_files`` (the 1.12.0 entry, keyed ``<id>--<version>``), and send library ids and digests, never a path. Run under
Node against a small stand-in for the page. Skipped where Node is not installed."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.review_gateway_service.test_clip_frame_pages_js import NODE, PAGE, STATIC

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

KEY = "wan22_i2v_a14b_4step_v1--1.12.0"


def run(source: str):
    files = json.dumps((STATIC / "features" / "clips" / "files.js").as_uri())
    script = (
        f"{PAGE}\nconst page = await import({files});\nconst KEY = {json.dumps(KEY)};\n"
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


def test_only_the_time_to_move_entry_takes_files() -> None:
    found = run(
        """
        const ttm = { id: KEY, supports: ["prompt", "clip_files"] };
        const plain = { id: "wan22_i2v_a14b_4step_v1", supports: ["prompt"] };
        return [page.takesFiles(ttm), page.takesFiles(plain), page.takesFiles(undefined),
                page.filePicker().settings(plain), page.filePicker().settings(ttm).problem];
        """
    )

    assert found[:4] == [True, False, False, {"settings": {}}]
    assert "required" in found[4]


def test_the_two_controls_are_the_drag_video_and_the_mask() -> None:
    assert run("return page.CONTROLS.map((c) => [c.key, c.tag]);") == [
        ["ttm_video", "ttm-drag"],
        ["ttm_mask", "ttm-mask"],
    ]
