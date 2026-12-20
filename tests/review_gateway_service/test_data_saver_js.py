"""PHONE-UX-26B: ``core/media.js`` and ``core/view.js`` run under Node, with no browser: the phone plays a clip's phone
version, and with data saver nothing starts by itself, a player reads only enough for its still picture, a grid asks
for small pictures and nothing is fetched ahead. Skipped where Node is not installed; the journeys are in
``tests/phone_e2e/test_phone_settings.py``."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

#: Just enough page for ``el`` to build a player, and a storage to keep the settings in.
PAGE = """
const node = (tag) => ({
  tag, attrs: {}, dataset: {},
  append() {},
  setAttribute(name, value) { this.attrs[name] = value; },
  addEventListener() {},
});
globalThis.document = { createElement: node, getElementById: () => node("div"), querySelector: () => null, body: node("body") };
const store = new Map();
globalThis.localStorage = {
  getItem: (name) => (store.has(name) ? store.get(name) : null),
  setItem: (name, value) => store.set(name, value),
  removeItem: (name) => store.delete(name),
};
const clip = { library_id: "lib-b", sha256: "bb", kind: "video", variants: ["thumb", "video"] };
const picture = { library_id: "lib-a", sha256: "aa", kind: "image", variants: ["thumb", "preview"] };
"""

LOOK = """
const player = media.mediaElement(clip);
return {
  src: player.attrs.src,
  poster: player.attrs.poster,
  preload: player.attrs.preload,
  autoplay: player.autoplay,
  grid: view.thumbUrl(picture, { size: 3 }),
};
"""


def run(source: str):
    modules = "".join(
        f"const {name} = await import({json.dumps((STATIC / 'core' / f'{name}.js').as_uri())});\n"
        for name in ("media", "view", "prefs")
    )
    script = f"{PAGE}\n{modules}const out = await (async () => {{ {source} }})();\nconsole.log(JSON.stringify(out));\n"
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_clip_plays_its_phone_version_by_default() -> None:
    assert run(LOOK) == {
        "src": "/media/lib-b/bb/video",
        "poster": "/media/lib-b/bb/thumb",
        "preload": "auto",
        "autoplay": True,
        "grid": "/media/lib-a/aa/preview",
    }


def test_data_saver_holds_the_clip_still_and_keeps_grid_pictures_small() -> None:
    assert run("prefs.setDataSaver(true); prefs.setAutoplay(true);" + LOOK) == {
        "src": "/media/lib-b/bb/video",
        "poster": "/media/lib-b/bb/thumb",
        "preload": "metadata",
        "autoplay": False,
        "grid": "/media/lib-a/aa/thumb",
    }


def test_data_saver_fetches_nothing_ahead() -> None:
    assert (
        run(
            """
        const asked = [];
        globalThis.Image = class { set src(url) { asked.push(url); } };
        Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
        prefs.setDataSaver(true);
        media.prefetch([clip, picture]);
        return asked;
        """
        )
        == []
    )
