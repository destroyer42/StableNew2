"""GALLERY-VIEW: ``core/view.js`` and ``core/select.js``'s ``narrow`` run under Node, with no browser: what is kept on the
phone and how a bad stored value falls back to today's look, which items a type filter leaves (only where the list holds
both types), which thumbnail a size asks for, and the controls (disabled at the ends, only the choices that apply).
Skipped where Node is not installed; the journeys are in ``tests/phone_e2e/test_gallery_view.py``."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.review_gateway_service.conftest import GATEWAY_ROOT

STATIC = GATEWAY_ROOT / "review_gateway" / "static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

#: Just enough page for ``el`` to build nodes, ``viewBar`` to find its button again, and a storage to keep choices in.
PAGE = """
const node = (tag) => ({
  tag, children: [], attrs: {}, listeners: {}, className: "", textContent: "", hidden: false, dataset: {}, disabled: false,
  append(...nodes) { this.children.push(...nodes); },
  replaceChildren(...nodes) { this.children = nodes; },
  setAttribute(name, value) { this.attrs[name] = value; },
  getAttribute(name) { return this.attrs[name]; },
  addEventListener(name, listener) { this.listeners[name] = listener; },
  focus() {},
  remove() {},
});
globalThis.document = { getElementById: () => node("div"), createElement: node, body: node("body"), querySelector: () => null };
const store = new Map();
globalThis.localStorage = {
  getItem: (name) => (store.has(name) ? store.get(name) : null),
  setItem: (name, value) => store.set(name, value),
  removeItem: (name) => store.delete(name),
};
const all = (one) => [one, ...one.children.filter(Boolean).flatMap(all)];
const press = (bar, id) => all(bar).find((one) => one.attrs["data-view"] === id);
"""

ITEMS = """
const picture = { library_id: "lib-a", sha256: "aa", media: "image", kind: "image", variants: ["thumb", "preview"] };
const clip = { library_id: "lib-b", sha256: "bb", media: "clip", kind: "video", variants: ["thumb", "video"] };
const laneImage = { library_id: "lib-c", sha256: "cc", media: "image", variants: [] };
"""


def run(source: str):
    script = (
        f"{PAGE}\n{ITEMS}\n"
        f"const view = await import({json.dumps((STATIC / 'core' / 'view.js').as_uri())});\n"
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


def test_a_phone_that_chose_nothing_gets_todays_look() -> None:
    assert run("return view.viewState();") == {"mode": "list", "size": 1, "type": "all"}


def test_a_stored_value_that_is_not_ours_is_the_default() -> None:
    found = run(
        """
        const seen = [];
        for (const [mode, size, type] of [['"banana"', "9", '"videos"'], ["{", "-1", "7"], ["null", "1.5", "null"], ['"grid"', "3", '"clip"']]) {
          localStorage.setItem("rg.view.mode", mode);
          localStorage.setItem("rg.view.size", size);
          localStorage.setItem("rg.view.type", type);
          seen.push(view.viewState());
        }
        return seen;
        """
    )
    default = {"mode": "list", "size": 1, "type": "all"}
    assert found[:3] == [default, default, default]
    assert found[3] == {"mode": "grid", "size": 3, "type": "clip"}


def test_a_type_filter_counts_only_where_the_list_holds_both_types() -> None:
    found = run(
        """
        const mixed = [picture, clip, laneImage];
        const state = (type) => ({ mode: "list", size: 1, type });
        const names = (items) => items.map((one) => one.library_id);
        return {
          clips: names(view.typed(mixed, mixed, state("clip"))),
          pictures: names(view.typed(mixed, mixed, state("image"))),
          all: names(view.typed(mixed, mixed, state("all"))),
          onlyPictures: names(view.typed([picture, laneImage], [picture, laneImage], state("clip"))),
          subset: names(view.typed([picture], mixed, state("clip"))),
          both: [view.holdsBoth(mixed), view.holdsBoth([picture]), view.holdsBoth([clip]), view.holdsBoth([])],
        };
        """
    )
    assert found["clips"] == ["lib-b"]
    assert found["pictures"] == ["lib-a", "lib-c"]
    assert found["all"] == ["lib-a", "lib-b", "lib-c"]
    assert found["onlyPictures"] == [
        "lib-a",
        "lib-c",
    ]  # a filter from another lane never empties this one
    assert (
        found["subset"] == []
    )  # a subset of a mixed list can come up empty, and the screen says so
    assert found["both"] == [True, False, False, False]


def test_the_largest_size_of_a_picture_asks_for_its_preview_and_nothing_else_does() -> None:
    found = run(
        """
        const at = (size) => ({ mode: "grid", size, type: "all" });
        return [
          view.thumbUrl(picture, at(1)),
          view.thumbUrl(picture, at(2)),
          view.thumbUrl(picture, at(3)),
          view.thumbUrl(clip, at(3)),
          view.thumbUrl(laneImage, at(3)),
        ];
        """
    )
    assert [url.rsplit("/", 1)[1] for url in found] == [
        "thumb",
        "thumb",
        "preview",
        "thumb",
        "thumb",
    ]


def test_the_controls_are_disabled_at_the_ends_and_offer_a_filter_only_for_both_types() -> None:
    found = run(
        """
        const labels = (bar) => Object.fromEntries(
          [...new Set(["list", "grid", "smaller", "larger", "all", "images", "clips"])].map((id) => [id, Boolean(press(bar, id))]));
        const one = [picture];
        const mixed = [picture, clip];
        const result = { onePicture: labels(view.viewBar(one, { change() {} })), mixed: labels(view.viewBar(mixed, { change() {} })) };
        result.runGrid = labels(view.viewBar(mixed, { list: false, change() {} }));
        const disabled = (size) => {
          localStorage.setItem("rg.view.size", String(size));
          const bar = view.viewBar(mixed, { change() {} });
          return [press(bar, "smaller").disabled, press(bar, "larger").disabled];
        };
        result.ends = [disabled(0), disabled(1), disabled(3)];
        let changed = 0;
        localStorage.setItem("rg.view.size", "1");
        const bar = view.viewBar(mixed, { change: () => changed++ });
        press(bar, "larger").listeners.click();
        press(bar, "clips").listeners.click();
        result.kept = [localStorage.getItem("rg.view.size"), localStorage.getItem("rg.view.type"), changed];
        return result;
        """
    )
    every = dict.fromkeys(["list", "grid", "smaller", "larger", "all", "images", "clips"], True)
    assert found["onePicture"] == {**every, "all": False, "images": False, "clips": False}
    assert found["mixed"] == every
    assert found["runGrid"] == {**every, "list": False, "grid": False}
    assert found["ends"] == [[True, False], [False, False], [False, True]]
    assert found["kept"] == ["2", '"clip"', 2]
