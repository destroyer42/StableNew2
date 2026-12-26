"""PHONE-LOADER-NARROW: the loader brings in only the features a screen's slots are asked for. The real ``core/loader.js``
runs under Node on made-up features that carry the real manifest; that a feature's entry says the truth about its places
is read from its files. The requests of a real page are counted in ``tests/phone_e2e/test_load_on_demand.py``."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from review_gateway.static_files import STATIC_DIR, describe_features, feature_ids, load_static

FILES = load_static(STATIC_DIR).files
FEATURES = {str(one["id"]): one for one in describe_features(FILES, feature_ids(FILES))}
#: The features the first screen (Review's home) loads; 32 before PHONE-LOADER-NARROW, 27 before PHONE-START-SPLIT.
#: It may only fall.
FIRST_SCREEN = 15
#: The features that come at start whatever the screen asks: the tab bar's, and those with work of their own at start or
#: on an event they may not miss. 25 before PHONE-START-SPLIT. One that only wants its catalog sections read names them in
#: ``sections`` and does not belong here.
AT_START = {"create", "inbox", "lanes", "pairing", "queued", "status"}
TOOL_SLOTS = ("item.tools", "form.tools")

#: Who contributes at each place. A new contributor is added here and in its own ``serves``.
SERVING = {
    "item.tools@rework": {"actions", "eyes", "prompt", "replay", "usepicture", "say"},
    "item.tools@clip": {"actions", "follow", "say"},
    "item.tools@continue": {"actions", "clips", "follow", "motionscene", "say"},
    "item.tools@again": {"clips", "say"},
    "item.tools@harvest": {"harvest"},
    "item.tools@storyboard": {"actions", "motionscene", "say"},
    "item.tools@whole": {"actions", "prompt", "clips"},
    "form.tools@item": {"learn", "recipes", "motion", "assist", "say"},
    "form.tools@batch": {"recipes", "motion"},
    "form.tools@pack": {"recipes"},
}
#: A place's word in a contributor's file that is not a place it contributes to.
OTHER_WORDS = {
    ("clips", "clip"): "the medium: laneOffered(..., 'clip')",
}
#: Features that are started only to listen, hear an action that wakes, and ask slots: what they ask is not brought in
#: for them, so each needs a reason why nothing of it is drawn before its own screen has loaded it.
HEARD_ALONE = {
    ("lanes", "decision:held"): "changes the lists it holds",
    ("lanes", "decision:undone"): "changes the lists it holds",
}


def text(name: str) -> str:
    return FILES[name].body.decode("utf-8")


def own_files(feature: str) -> dict[str, str]:
    return {
        name: text(name)
        for name in FILES
        if name.startswith(f"features/{feature}/") and name.endswith(".js")
    }


def places() -> set[str]:
    block = re.search(r"const PLACES = Object\.freeze\(\{(.*?)\}\);", text("core/slots.js"), re.S)
    assert block
    lists = re.findall(r'"([a-z.]+)": \[([^\]]*)\]', block[1])
    return {f"{slot}@{one}" for slot, names in lists for one in re.findall(r'"(\w+)"', names)}


def serves(feature: str) -> set[str]:
    return {f"{slot}@{one}" for slot, ones in FEATURES[feature]["serves"].items() for one in ones}


def loaded_for(tmp_path: Path, *routes: tuple[str, str]) -> list[str]:
    """The features the real loader imports for the start of the app and then these routes (pattern, tab)."""

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    shutil.copytree(STATIC_DIR / "core", tmp_path / "core")
    (tmp_path / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    for feature in FEATURES:
        folder = tmp_path / "features" / feature
        folder.mkdir(parents=True)
        (folder / "feature.js").write_text(
            f'globalThis.asked.push("{feature}");\nexport default {{ id: "{feature}", order: 1 }};\n',
            encoding="utf-8",
        )
    script = """
const node = () => ({ dataset: {}, style: {}, classList: { add() {}, remove() {}, toggle() {} }, append() {},
  replaceChildren() {}, setAttribute() {}, addEventListener() {}, querySelector: () => null });
globalThis.asked = [];
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.location = { hash: "", pathname: "/" };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.document = { createElement: node, getElementById: node, body: node(), documentElement: node(),
  addEventListener() {}, querySelectorAll: () => [],
  querySelector: () => ({ ...node(), content: MANIFEST }) };
const { createLoader } = await import("./core/loader.js");
const loader = createLoader();
await loader.start();
for (const [pattern, tab] of ROUTES) await loader.ensure({ pattern, tab });
console.log(JSON.stringify(globalThis.asked));
process.exit(0);
"""
    script = script.replace("MANIFEST", json.dumps(json.dumps(list(FEATURES.values()))))
    (tmp_path / "run.js").write_text(
        script.replace("ROUTES", json.dumps(list(routes))), encoding="utf-8"
    )
    done = subprocess.run(
        [node, "run.js"], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def test_only_features_with_work_at_start_load_before_a_screen_asks(tmp_path: Path) -> None:
    assert set(loaded_for(tmp_path)) == AT_START


def test_the_first_screen_loads_no_more_than_its_limit(tmp_path: Path) -> None:
    opened = loaded_for(tmp_path, ("#/", "review"))

    assert len(opened) == len(set(opened))
    assert not set(opened) & {"actions", "assist", "harvest", "info", "prompt", "triage"}
    assert "motion" in opened, "Make clips on a selection is one tap away and has its button"
    assert len(opened) <= FIRST_SCREEN, sorted(opened)


def test_a_picture_s_screen_has_everyone_its_sheets_and_forms_draw(tmp_path: Path) -> None:
    opened = set(loaded_for(tmp_path, ("#/", "review"), ("#/triage/:run/:item?", "review")))

    everyone = {one for one in FEATURES if set(TOOL_SLOTS) & set(FEATURES[one]["fills"])}
    assert everyone <= opened


def test_a_lane_has_harvest_before_it_is_drawn(tmp_path: Path) -> None:
    assert "harvest" in loaded_for(tmp_path, ("#/lanes/:id", "lanes"))


@pytest.mark.parametrize("place", sorted(SERVING))
def test_who_contributes_at_a_place_is_declared_for_it(place: str) -> None:
    slot, _, word = place.partition("@")
    fillers = {one for one in FEATURES if slot in FEATURES[one]["fills"]}
    assert {one for one in fillers if place in serves(one)} == SERVING[place]
    if slot == "form.tools":
        return
    for feature in fillers:
        for name, source in own_files(feature).items():
            code = re.sub(r"^  (?:serves|shows|via): .*$|//.*$", "", source, flags=re.M)
            if not re.search(r"\bplace\b", code):
                continue
            named = (
                re.search(r"!place\b|\bplace (?:&&|\?)", code)
                if word == "whole"
                else re.search(rf'"{word}"|^\s+{word}: \[', code, re.M)
            )
            if named and (feature, word) not in OTHER_WORDS:
                assert place in serves(feature), f"{name} contributes at {place}; add it to serves"


def test_every_contributor_to_a_tool_slot_names_its_places() -> None:
    assert set(SERVING) == places()
    for feature, one in FEATURES.items():
        for slot in set(TOOL_SLOTS) & set(one["fills"]):
            assert one["serves"].get(slot), f"{feature} fills {slot}: name its places in serves"


def test_what_an_entry_names_exists_and_is_its_own() -> None:
    known = places()
    for feature, one in FEATURES.items():
        assert serves(feature) <= known, feature
        assert set(one["serves"]) <= set(one["fills"]), feature
        assert {ask for ask in one["asks"] if "@" in ask} <= known, feature
        assert set(one["via"]) <= set(one["fills"]), feature
        for slot, asks in one["via"].items():
            assert set(asks) <= set(one["asks"]), (feature, slot)
        entry = text(f"features/{feature}/feature.js")
        written = len(re.findall(r"^\s*(?:serves|shows|via):", entry, re.M))
        shown = set(re.findall(r'"([\w.@]+)"', "".join(re.findall(r"^  shows: .*$", entry, re.M))))
        assert shown <= set(one["asks"]), f"{feature} says it shows what its code never asks"
        assert written == bool(one["serves"]) + bool(shown) + bool(one["via"]), (
            f"{feature}: serves, shows and via are one line of plain text each"
        )


def test_every_ask_of_a_tool_slot_is_for_a_place_its_feature_names() -> None:
    for feature, one in FEATURES.items():
        for name, source in own_files(feature).items():
            for call in re.finditer(r'\.render\("item\.tools", \{([^}]*)\}', source):
                word = re.search(r'place: "(\w+)"', call[1])
                if word or "place" not in call[1]:
                    ask = f"item.tools@{word[1] if word else 'whole'}"
                    assert ask in one["asks"], f"{name} asks {ask}; add it to shows"


def test_an_action_heard_by_a_feature_that_came_alone_draws_no_slot() -> None:
    loader = text("core/loader.js")
    eager, waking = (
        set(re.findall(r'"([a-z:]+)"', re.search(pattern, loader, re.S)[1]))
        for pattern in (r"EAGER_TOPICS = \[(.*?)\]", r"WAKING = new Set\(\[(.*?)\]\)")
    )
    heard = {
        (feature, topic)
        for feature, one in FEATURES.items()
        if set(one["on"]) & eager and one["asks"]
        for topic in set(one["on"]) & waking
    }
    assert heard == set(HEARD_ALONE)
