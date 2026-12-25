"""PHONE-LOADER-MANIFEST-FRAGILE: the loader's manifest is read from each ``feature.js`` by pattern, so a slot fill or an
event written anywhere else, or named by a variable, would be missed without a word. This check names the file and line."""

from __future__ import annotations

import re
from collections.abc import Mapping

from review_gateway.static_files import (
    STATIC_DIR,
    StaticFile,
    describe_features,
    feature_ids,
    load_static,
)

#: Calls the manifest does not list and need not: each subscribes only to feed something its own code has on screen, so
#: the feature is loaded already and there is nothing to wake. Add a line only when that is true; otherwise name the
#: slot or topic in the feature's ``feature.js``.
ON_SCREEN_ONLY = {
    ("features/actions/actions.js", "form:apply"): "fills the words box it has just drawn",
    ("features/analytics/copy.js", "session:lost"): "drops the copy this file has read",
    ("features/clips/sheets.js", "form:apply"): "fills the open clip sheet",
    ("features/models/data.js", "session:lost"): "drops the copy this file has read",
    ("features/prompt/prompt.js", "form:apply"): "fills the open prompt editor",
    ("features/recipes/tools.js", "form:applied"): "writes the answer on the open recipe sheet",
    ("features/triage/chips.js", "decision:held"): "draws the chip row on a triage screen",
    ("features/triage/chips.js", "decision:undone"): "hides the chip row it is showing",
}

#: ``x.on(...)`` and ``x.contribute(...)``, whatever ``x`` is called; group "name" is empty unless a plain string.
_CALL = re.compile(
    r"""\.(?P<kind>on|contribute)\s*\(\s*(?:(?P<quote>["'`])(?P<name>[^"'`$]*)(?P=quote))?"""
)
#: Ways of holding on to ``on`` or ``contribute`` so that the call no longer reads as one.
_HELD = (
    re.compile(r"\bbus\.on\b(?!\s*\()"),
    re.compile(r"\.contribute\b(?!\s*\()"),
    re.compile(r"\{[^{}]*\b(?:on|contribute)\b[^{}]*\}\s*=\s*(?:bus|slots)\b"),
    re.compile(r"(?<![.\w])(?:bus|slots)\[[^\]]*\]\s*\("),
)


def acted_on(loader: str) -> set[str]:
    """The topics that load a feature; any other is only heard by one that is loaded already."""

    found: set[str] = set()
    for pattern in (r"const EAGER_TOPICS = \[(.*?)\];", r"const WAKING = new Set\(\[(.*?)\]\);"):
        block = re.search(pattern, loader, re.DOTALL)
        assert block, f"loader.js no longer has {pattern}"
        found.update(re.findall(r'"([a-z:]+)"', block[1]))
    return found


def _line(source: str, at: int) -> int | None:
    """The line of ``at``, or None when it is inside a comment that line starts."""

    before = source[source.rfind("\n", 0, at) + 1 : at]
    if before.lstrip().startswith(("//", "/*", "*")) or " // " in before:
        return None
    return source.count("\n", 0, at) + 1


def hidden_from_manifest(
    files: Mapping[str, StaticFile],
    topics: set[str],
    allowed: Mapping[tuple[str, str], str],
) -> list[str]:
    """One "file:line: why" for each fill or event the manifest of its feature does not list."""

    problems = []
    used = set()
    for feature in describe_features(files, feature_ids(files)):
        prefix = f"features/{feature['id']}/"
        for path, file in sorted(files.items()):
            if not (path.startswith(prefix) and path.endswith(".js")):
                continue
            source = file.body.decode("utf-8")
            for held in _HELD:
                for match in held.finditer(source):
                    if line := _line(source, match.start()):
                        problems.append(f"{path}:{line}: `{match[0]}` hides what it fills or hears")
            for call in _CALL.finditer(source):
                line = _line(source, call.start())
                if not line:
                    continue
                kind, name = call["kind"], call["name"]
                if name is None:
                    problems.append(f"{path}:{line}: .{kind}() is given its name by a variable")
                    continue
                if name in feature["fills" if kind == "contribute" else "on"]:
                    continue
                if kind == "on" and name not in topics:
                    continue
                if (path, name) in allowed:
                    used.add((path, name))
                    continue
                problems.append(
                    f'{path}:{line}: .{kind}("{name}") is not in the manifest of {feature["id"]}'
                )
    problems.extend(
        f"{path}: the exception for {name} matches nothing"
        for path, name in sorted(set(allowed) - used)
    )
    return problems


def test_no_feature_hides_a_fill_or_an_event_from_the_loader() -> None:
    files = load_static(STATIC_DIR).files
    topics = acted_on(files["core/loader.js"].body.decode("utf-8"))

    assert {"app:started", "session:lost", "form:apply", "item:tools"} <= topics
    problems = hidden_from_manifest(files, topics, ON_SCREEN_ONLY)
    assert not problems, "name these in the feature's feature.js:\n" + "\n".join(problems)


def made_up(**sources: str) -> dict[str, StaticFile]:
    """A feature "toy" of these modules: ``feature`` is its entry, the others sit beside it."""

    return {
        f"features/toy/{name}.js": StaticFile(source.encode("utf-8"), "text/javascript", "")
        for name, source in sources.items()
    }


def check(
    files: Mapping[str, StaticFile], allowed: Mapping[tuple[str, str], str] | None = None
) -> list[str]:
    return hidden_from_manifest(files, {"app:started", "item:tools"}, allowed or {})


ENTRY = """export default {
  order: 1,
  start({ bus, slots }) {
    slots.contribute("item.tools", draw);
    bus.on("item:tools", open);
  },
};
"""


def test_what_the_entry_lists_is_not_flagged_wherever_else_it_is_written() -> None:
    other = """// bus.on(topic, fn) in a comment is no call
slots.contribute("item.tools", more);
bus.on(
  "item:tools",
  again,
);
bus.on("route:start", leave); // loads nothing, so it need not be listed
const mine = state.slots[row];
"""

    assert check(made_up(feature=ENTRY, other=other)) == []


def test_a_fill_or_event_in_a_sub_module_is_named_with_its_file_and_line() -> None:
    other = 'const a = 1;\nslots.contribute("more.rows", row);\nbus.on("app:started", go);\n'

    assert check(made_up(feature=ENTRY, other=other)) == [
        'features/toy/other.js:2: .contribute("more.rows") is not in the manifest of toy',
        'features/toy/other.js:3: .on("app:started") is not in the manifest of toy',
    ]


def test_a_name_held_in_a_variable_is_flagged_even_in_the_entry() -> None:
    later = [
        'const topic = "app:started";',
        "bus.on(topic, go);",
        "hooks.contribute(SLOT, row);",
        "bus.on(`x:${id}`, go);",
    ]
    entry = ENTRY + "\n".join(later)

    found = check(made_up(feature=entry))

    assert [problem.split(": ")[0] for problem in found] == [
        f"features/toy/feature.js:{line}" for line in (9, 10, 11)
    ]
    assert all("variable" in problem for problem in found)


def test_a_call_held_under_another_name_is_flagged() -> None:
    other = 'const hear = bus.on;\nconst { contribute } = slots;\nslots["contribute"]("more.rows", row);\n'

    found = check(made_up(feature=ENTRY, other=other))

    assert [problem.split(": ")[0] for problem in found] == [
        f"features/toy/other.js:{line}" for line in (1, 2, 3)
    ]


def test_a_renamed_bus_is_still_read() -> None:
    other = 'export const listen = (events) => events.on("app:started", go);\n'

    assert check(made_up(feature=ENTRY, other=other)) == [
        'features/toy/other.js:1: .on("app:started") is not in the manifest of toy'
    ]


def test_an_exception_covers_its_call_and_is_flagged_once_it_is_stale() -> None:
    allowed = {("features/toy/other.js", "app:started"): "only while on screen"}

    assert check(made_up(feature=ENTRY, other='bus.on("app:started", go);\n'), allowed) == []
    assert check(made_up(feature=ENTRY), allowed) == [
        "features/toy/other.js: the exception for app:started matches nothing"
    ]
