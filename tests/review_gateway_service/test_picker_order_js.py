"""The two phone lists whose first entry is also a start: drawn by name, while the start stays the PC's first."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.review_gateway_service.test_clip_frame_pages_js import NODE, PAGE, STATIC

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")


def run(module: str, source: str):
    page = json.dumps((STATIC / "features" / module).as_uri())
    script = (
        f"{PAGE}\nconst page = await import({page});\n"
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


def test_the_pack_lists_model_box_is_sorted_and_starts_on_the_pcs_first() -> None:
    models = [{"id": "z", "label": "Zeta"}, {"id": "a", "label": "alpha"}]
    found = run(
        "create/packfit.js",
        f"const models = {json.dumps(models)};"
        "return { shown: page.shownModels(models).map((one) => one.label), start: page.chosenModel(models) };",
    )
    assert found == {"shown": ["alpha", "Zeta"], "start": "z"}
