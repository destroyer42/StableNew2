"""PHONE-SECTION-NEVER-ASKED: a catalog section a feature reads is asked for too, by the feature's own code, by the core,
or by its name in an entry's ``sections`` (PHONE-START-SPLIT). One that is only read stays empty on a new phone, and no
test without a browser saw it. The second half runs the real ``core/sections.js`` under Node."""

from __future__ import annotations

import json
import posixpath
import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest
from review_gateway.static_files import STATIC_DIR, describe_features, feature_ids, load_static

FILES = load_static(STATIC_DIR).files
SOURCES = {name: file.body.decode("utf-8") for name, file in FILES.items() if name.endswith(".js")}
NAMED = {
    str(one["id"]): list(one["sections"]) for one in describe_features(FILES, feature_ids(FILES))
}

#: Reads by a name the code makes as it runs, and why each is asked for. A new one needs its reason here.
BY_VARIABLE = {
    ("core/catalog.js", "name"): "refreshSection's own copy",
    ("core/sections.js", "name"): "the reader of the named sections",
    ("core/start.js", "name"): "the revisions of START_SECTIONS, for the start-up call",
    ("features/characters/feature.js", "name"): "a list of its own sections",
    ("features/create/packs.js", "page === 1 ? `pack/${pack.id}` : `pack/${pack.id}/${page}`"): (
        "refreshPack asks for every page of the pack it shows"
    ),
    (
        "features/create/packwords.js",
        "pageName(pack, page)",
    ): "refreshWords asks for the same pages",
    ("features/lanes/model.js", "name"): "pageNames, which refreshLanes asks for",
    ("features/learn/learned.js", "name"): "the section it asks for in the same loop",
    ("features/learn/learned.js", "watched"): "the section it asks for after an answer",
    ("features/recipes/book.js", "name"): "recipes and its pages, which sync asks for",
}

#: Reads by the core that a feature asks for, and which one: it has to load at start (test_loader_places).
ASKED_BY_A_FEATURE = {
    ("core/lanefree.js", "lanes"): "features/lanes, which loads at start",
    ("core/lanefree.js", "lanes/*/*"): "features/lanes, which loads at start",
}

_COMMENT = re.compile(r"^\s*//.*$|(?<=[\s;{(,])// .*$", re.MULTILINE)
_READ = re.compile(r"(?<![\w.])section\(((?:[^()]|\([^()]*\))+)\)")
_ASK = re.compile(r"(?<![\w.])refreshSection\(((?:[^(),]|\([^()]*\))+)")
#: ``[A, "b", ...pages].map((name) => refreshSection(name``: the list is what is asked for.
_ASK_LIST = re.compile(r"\[([^\[\]]*)\]\s*\.map\(\((\w+)\) => refreshSection\(\2\b")
_CONST = re.compile(r'^(?:export )?const (\w+) = "([^"]+)";', re.MULTILINE)
_IMPORT = re.compile(r'^import \{([^}]*)\} from "([^"]+)";', re.MULTILINE)


def constants(sources: Mapping[str, str], path: str) -> dict[str, str]:
    """The plain-text constants a file knows, its own and those it imports, by the name it uses."""

    found = dict(_CONST.findall(sources[path]))
    for names, address in _IMPORT.findall(sources[path]):
        there = posixpath.normpath(posixpath.join(posixpath.dirname(path), address))
        theirs = dict(_CONST.findall(sources.get(there, "")))
        for entry in filter(None, (one.strip() for one in names.split(","))):
            name, *known = entry.split(" as ")
            if name in theirs:
                found[known[0] if known else name] = theirs[name]
    return found


def name_of(argument: str, known: Mapping[str, str]) -> str | None:
    """The section an argument names, the numbers and ids in it as "*"; None when only the running code knows."""

    argument = argument.strip()
    if text := re.fullmatch(r'"([^"]+)"', argument):
        return text[1]
    if text := re.fullmatch(r"`([^`]+)`", argument):
        return re.sub(r"\$\{[^}]*\}", "*", text[1])
    return known.get(argument)


def never_asked(
    sources: Mapping[str, str],
    named: Mapping[str, list[str]],
    allowed: Mapping[tuple[str, str], str],
) -> list[str]:
    """One "file: why" for each section that is read and that nobody the reader can count on asks for."""

    reads: list[tuple[str, str]] = []
    asks: dict[str, set[str]] = {}
    problems = []
    used = set()
    for path, text in sorted(sources.items()):
        source = _COMMENT.sub("", text)
        owner = "/".join(path.split("/")[: 2 if path.startswith("features/") else 1])
        known = constants(sources, path)
        mine = asks.setdefault(owner, set())
        for argument in _ASK.findall(source):
            mine.add(name_of(argument, known) or "")
        for listed, _ in _ASK_LIST.findall(source):
            mine.update(name_of(one, known) or "" for one in listed.split(","))
        for argument in _READ.findall(source):
            if name := name_of(argument, known):
                reads.append((path, name))
            elif (path, argument.strip()) in allowed:
                used.add((path, argument.strip()))
            else:
                problems.append(f"{path}: section({argument.strip()}) is not a plain name")
    everywhere = {re.split("[@/]", one)[0] for names in named.values() for one in names}
    for path, name in reads:
        owner = "/".join(path.split("/")[: 2 if path.startswith("features/") else 1])
        # A page ("lanes/<id>/2") comes with its head, whoever reads the head knows how many there are.
        wanted = {name, name.split("/")[0]}
        if (path, name) in allowed:
            used.add((path, name))
        elif not wanted & (everywhere | asks[owner] | asks.get("core", set())):
            problems.append(f"{path}: reads {name}, which nobody asks for")
    problems.extend(
        f"{path}: the exception for {argument} matches nothing"
        for path, argument in sorted(set(allowed) - used)
    )
    return problems


def test_every_section_that_is_read_is_asked_for() -> None:
    problems = never_asked(SOURCES, NAMED, BY_VARIABLE | ASKED_BY_A_FEATURE)
    assert not problems, 'name it in the feature\'s "sections":\n' + "\n".join(problems)


def test_a_made_up_feature_that_forgets_to_ask_is_found() -> None:
    entry = 'const NAME = "toy_list";\nconst rows = () => section(NAME)?.body?.rows;\n'
    asking = entry + "const sync = () => refreshSection(NAME);\n"
    other = {"features/other/other.js": 'refreshSection("toy_list");\n'}
    path = "features/toy/feature.js"

    forgotten = [f"{path}: reads toy_list, which nobody asks for"]
    assert never_asked({path: entry}, {}, {}) == forgotten
    assert never_asked({path: entry, **other}, {}, {}) == forgotten, "the other may not be loaded"
    assert never_asked({path: entry + '// refreshSection("toy_list");\n'}, {}, {}) == forgotten
    assert never_asked({path: asking}, {}, {}) == []
    assert never_asked({path: entry}, {"toy": ["toy_list@30"]}, {}) == []
    listed = entry + "await Promise.all([OTHER, NAME].map((name) => refreshSection(name, 0)));\n"
    assert never_asked({path: listed}, {}, {}) == []


def test_a_section_read_by_a_name_nobody_can_check_needs_its_reason() -> None:
    path = "features/toy/feature.js"
    source = {path: "const body = (which) => section(which)?.body;\n"}

    assert never_asked(source, {}, {}) == [f"{path}: section(which) is not a plain name"]
    assert never_asked(source, {}, {(path, "which"): "its caller asks"}) == []
    assert never_asked({path: ""}, {}, {(path, "which"): "its caller asks"}) == [
        f"{path}: the exception for which matches nothing"
    ]


def test_what_an_entry_names_is_a_section_the_phone_may_ask_for() -> None:
    contract = re.search(r"SECTION_NAME =\s*/(.*)/;", SOURCES["core/contract.js"])
    assert contract
    pattern = re.compile(contract[1].replace("\\/", "/"))
    for feature, names in NAMED.items():
        entry = SOURCES[f"features/{feature}/feature.js"]
        lines = re.findall(r"^\s*sections:.*$", entry, re.MULTILINE)
        assert len(lines) == bool(names), f"{feature}: sections is one line of plain text"
        assert len(re.findall(r'"', lines[0] if lines else "")) == 2 * len(names), feature
        for name in names:
            assert pattern.match(re.split("[@/]", name)[0]), (feature, name)


def run(tmp_path: Path, script: str) -> object:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is not installed")
    shutil.copytree(STATIC_DIR / "core", tmp_path / "core")
    (tmp_path / "package.json").write_text('{"type": "module"}', encoding="utf-8")
    (tmp_path / "run.js").write_text(PAGE + script + "\nprocess.exit(0);\n", encoding="utf-8")
    done = subprocess.run(
        [node, "run.js"], cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


#: A gateway that answers each section from ``bodies`` and any other with 404, and keeps what it was asked for.
PAGE = """
const node = () => ({ dataset: {}, style: {}, classList: { add() {}, remove() {}, toggle() {} }, append() {},
  replaceChildren() {}, setAttribute() {}, addEventListener() {}, querySelector: () => null });
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.location = { hash: "", pathname: "/" };
const store = new Map();
globalThis.localStorage = { getItem: (name) => store.get(name) ?? null, setItem: (name, value) => store.set(name, value),
  removeItem: (name) => store.delete(name) };
globalThis.document = { createElement: node, getElementById: node, body: node(), documentElement: node(),
  addEventListener() {}, querySelectorAll: () => [], querySelector: node };
const bodies = {};
let calls = [];
globalThis.fetch = async (path) => {
  calls.push(path);
  const found = path === "/api/session" ? { scopes } : bodies[path.replace("/api/catalog/", "")];
  return { ok: Boolean(found), status: found ? 200 : 404, json: async () => found ?? { error: "none" } };
};
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));
const { bus } = await import("./core/bus.js");
const { slots } = await import("./core/slots.js");
const { keepSections, sectionsOf } = await import("./core/sections.js");
"""


def test_the_core_reads_the_named_sections_and_their_pages(tmp_path: Path) -> None:
    asked = run(
        tmp_path,
        """
globalThis.scopes = ["review", "queue"];
bodies.recipes = { name: "recipes", revision: "r1", body: { pages: 3 } };
bodies.packs = { name: "packs", revision: "p1", body: {} };
keepSections([{ sections: ["recipes/*", "packs"] }, { sections: ["packs@30"] }, {}]);
bus.emit("app:started");
await settle();
const first = calls;
calls = [];
bus.emit("app:refresh");
slots.ask("home.prepare");
await settle();
console.log(JSON.stringify({ first, again: calls, kept: store.has("rg.section.packs"),
  ages: sectionsOf([{ sections: ["a_b", "c@30"] }, { sections: ["c"] }]) }));
""",
    )

    assert isinstance(asked, dict)
    names = ["recipes", "packs", "recipes/1", "recipes/2"]
    assert sorted(asked["first"]) == sorted(
        ["/api/session", *(f"/api/catalog/{name}" for name in names)]
    )
    assert asked["again"] == [], "asked for a moment ago"
    assert asked["kept"] is True
    assert asked["ages"] == [
        {"name": "a_b", "paged": False, "age": 60000},
        {"name": "c", "paged": False, "age": 30000},
    ]


def test_a_phone_without_the_queue_grant_asks_for_no_section(tmp_path: Path) -> None:
    asked = run(
        tmp_path,
        """
globalThis.scopes = ["review"];
keepSections([{ sections: ["packs"] }]);
bus.emit("app:started");
await settle();
console.log(JSON.stringify(calls));
""",
    )

    assert asked == ["/api/session"]
