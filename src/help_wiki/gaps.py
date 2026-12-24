"""Every setting and feature has help, or is one of the known gaps in ``help/gaps.json`` (HELP-WIKI HW-2).

The list started with the gaps of the day it was made and only gets shorter. A line is a setting's kind and name with its
range, step, choices and default as far as the code says them, so a setting that changes no longer matches its line and
needs its page. The files in the list are for the reader: a line counts wherever its setting now stands, so moving code
changes nothing. A label, a colour or the layout is not part of a line.
"""

from __future__ import annotations

import ast
import json
import re
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from src.help_wiki.base import merge_base, text_at, unpack
from src.help_wiki.controls import GUI, PHONE_CONTROL, ROOT, Control, Scan
from src.help_wiki.pages import HelpPage, load_pages
from src.help_wiki.phone import PAGES, PhoneScan
from src.utils.atomic_io import atomic_write_bytes

LIST = "help/gaps.json"
REWRITE = "run python tools/help_wiki.py gaps"
WHAT_TO_DO = (
    "write its text in a page under help/ and use that id beside the control (help/README.md says how). "
    f'Only if its name says it all, give it a short reason under "none" in {LIST}'
)
#: Forms that make or change a clip; the others make a picture. The phone's ``helpedKey`` divides them alike.
_CLIP = re.compile(r"clip|video|follow|movement|motion|continue")
DESCRIBED = "phone setting "
_AREAS = (("image", "faces", "prompts"), ("video", "motion"))


class Found(NamedTuple):
    """What the code of a tree has: its settings, its features, and the features a page covers."""

    controls: tuple[Control, ...]
    features: frozenset[str]
    covered: frozenset[str]
    #: The ids the scan saw beside a PC control.
    used: frozenset[str]


def _ids(pages: Iterable[HelpPage]) -> set[str]:
    return {entry.id for page in pages for entry in (page.entry, *page.settings)}


def _phone_keys(pages: Iterable[HelpPage]) -> set[tuple[str, str]]:
    """``(area, key)`` of every setting of the PC's descriptions that a page explains."""

    return {
        (page.id.split(".", 1)[0], key)
        for page in pages
        for row in (page.header, *(page.header.get("settings") or []))
        for key in row.get("phone_keys") or []
    }


def settings(root: Path) -> tuple[list[Control], set[str]]:
    """Every setting of the PC screens and the phone, with whether a page explains it, and the ids seen on the PC."""

    pages = load_pages(root / "help").values()
    ids, keys = _ids(pages), _phone_keys(pages)
    described = []
    for place, line in Scan(root, PHONE_CONTROL, ids).described():
        name, _, offers = line.partition(": ")
        areas = _AREAS[bool(_CLIP.search(Path(place).name))]
        helped = any((area, name) in keys for area in areas)
        described.append(Control(place, f"{DESCRIBED}{name}", offers, helped))
    screens = Scan(root, GUI, ids)
    found = [*screens.controls(), *PhoneScan(root, ids).controls(), *described]
    return found, screens.used


def _calls(root: Path, tree: str, name: str) -> Iterator[ast.Call]:
    for path in sorted((root / tree).rglob("*.py")):
        text = path.read_text(encoding="utf-8-sig")
        if f"{name}(" in text:
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, ast.Call):
                    if name == getattr(node.func, "attr", getattr(node.func, "id", "")):
                        yield node


def _tabs(root: Path) -> Iterator[str]:
    for call in _calls(root, "src/gui", "add_tab"):
        if call.args and isinstance(call.args[0], ast.Constant):
            yield str(call.args[0].value)
    lazy = root / "src/gui/lazy_tabs_v2.py"
    for node in ast.walk(ast.parse(lazy.read_text(encoding="utf-8"))) if lazy.is_file() else ():
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "").endswith("_TABS"):
            assert isinstance(node.value, ast.Tuple)
            for row in node.value.elts:
                yield ast.literal_eval(row.elts[0])  # type: ignore[attr-defined]


def _screens(root: Path) -> Iterator[str]:
    for tree in ("core", "features"):
        for path in sorted((root / PAGES / tree).rglob("*.js")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.lstrip().startswith(("//", "*", "/*")):
                    yield from re.findall(r'\bpattern: "(#/[^"]*)"', line)


def features(root: Path) -> set[str]:
    """Tabs, phone screens, finishing passes, video workflows and stages, as ``kind:name``."""

    from src.generation_profiles.startup import STAGE_NAMES
    from src.video.workflow_catalog import build_builtin_workflow_specs

    found = {f"tab:{one}" for one in _tabs(root)} | {f"screen:{one}" for one in _screens(root)}
    for call in _calls(root, "src/video", "FinishingPass"):
        for word in call.keywords:
            if word.arg == "pass_id" and isinstance(word.value, ast.Constant):
                found.add(f"pass:{ast.literal_eval(word.value)}")
    found |= {f"workflow:{one.workflow_id}" for one in build_builtin_workflow_specs()}
    return found | {f"stage:{one}" for one in STAGE_NAMES}


@cache
def look(root: Path) -> Found:
    pages = load_pages(root / "help").values()
    covered = {one for page in pages for one in page.header.get("covers") or []}
    controls, used = settings(root)
    return Found(tuple(controls), frozenset(features(root)), frozenset(covered), frozenset(used))


# --- the list -------------------------------------------------------------------------------------------------------


def read(root: Path = ROOT) -> dict[str, Any]:
    path = root / LIST
    given = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    return {"gaps": {}, "features": [], "none": {}, **given}


def _lines(listing: dict[str, Any]) -> Counter[str]:
    return Counter(line for lines in listing["gaps"].values() for line in lines)


def _without(
    controls: Iterable[Control], none: dict[str, dict[str, str]]
) -> tuple[list[Control], list[str]]:
    """The settings that need help and have none, and the ``none`` lines that fit no setting any more."""

    bare = [one for one in controls if not one.helped]
    here = {(one.place, one.name) for one in bare}
    # A reason goes along when its setting moves to another file.
    moved = Counter(
        name for place, names in none.items() for name in names if (place, name) not in here
    )
    left = []
    for one in bare:
        if one.name in none.get(one.place, {}):
            continue
        if moved[one.name] > 0:
            moved[one.name] -= 1
            continue
        left.append(one)
    return left, sorted(moved.elements())


def _old_lines(root: Path, commit: str) -> Counter[str]:
    """What this scan finds without help in the code of ``commit``. A scan that sees more than it did may list that."""

    with tempfile.TemporaryDirectory(prefix="help-wiki-") as folder:
        target = Path(folder).resolve()
        unpack(root, commit, ("src", PAGES, "help"), target)
        return Counter(one.line for one in settings(target)[0] if not one.helped)


def _allowed(
    root: Path, wanted: Counter[str], features_wanted: set[str]
) -> tuple[Counter[str], set[str]]:
    """The lines and features the merge base does not have: they may not be added to the list."""

    commit = merge_base(root)
    if not commit:
        return Counter(), set()
    text = text_at(root, commit, LIST)
    before = {"gaps": {}, "features": [], **json.loads(text or "{}")}
    added = wanted - _lines(before)
    if added:
        added = wanted - (_lines(before) | _old_lines(root, commit))
    return added, features_wanted - set(before["features"]) if text else set()


def problems(root: Path = ROOT) -> list[str]:
    """New and changed settings and features without help, lines that are done, and lines added to the list."""

    found, listing = look(root), read(root)
    bare, idle = _without(found.controls, listing["none"])
    listed, missing = _lines(listing), Counter(one.line for one in bare)
    new, gone = missing - listed, listed - missing
    names = Counter(line.partition(": ")[0] for line in gone.elements())
    said = []
    for one in bare:
        if new[one.line] <= 0:
            continue
        new[one.line] -= 1
        changed = names[one.name] > 0
        names[one.name] -= changed
        how = "changed and has no help yet" if changed else "is new and has no help"
        said.append(f"{one.place}: the setting '{one.line}' {how}: {WHAT_TO_DO}")
    said += [
        f"{LIST}: '{line}' has help now, changed or is gone: {REWRITE}" for line in sorted(gone)
    ]
    said += [
        f"{LIST}: 'none' names '{name}', which is no setting without help: take it out"
        for name in idle
    ]
    said += [
        f"{LIST}: 'none' needs a short reason for '{name}' in {place}"
        for place, names_here in listing["none"].items()
        for name, why in names_here.items()
        if not 5 <= len(why.strip()) <= 120
    ]
    open_features = found.features - found.covered
    said += [
        f"{one} is new and has no help: write a page under help/ and name it there with covers: ['{one}']"
        for one in sorted(open_features - set(listing["features"]))
    ]
    said += [
        f"{LIST}: '{one}' has a page now or is gone: {REWRITE}"
        for one in sorted(set(listing["features"]) - open_features)
    ]
    said += [
        f"a page covers {one}, which does not exist"
        for one in sorted(found.covered - found.features)
    ]
    more, more_features = _allowed(root, listed, set(listing["features"]))
    said += [
        f"{LIST}: '{line}' was added to the list, which may only get shorter: {WHAT_TO_DO}"
        for line in sorted([*more, *more_features])
    ]
    return said + [f"help page {one}: no code uses this id" for one in unused(root)]


def rewrite(root: Path = ROOT) -> None:
    """Takes out what is done. What is new stays out, so the check goes on naming it."""

    found, listing = look(root), read(root)
    bare, _idle = _without(found.controls, listing["none"])
    refused, refused_features = _allowed(
        root, Counter(one.line for one in bare), set(found.features - found.covered)
    )
    gaps: dict[str, list[str]] = {}
    for one in sorted(bare):
        if refused[one.line] > 0:
            refused[one.line] -= 1
        else:
            gaps.setdefault(one.place, []).append(one.line)
    listing["gaps"] = gaps
    listing["features"] = sorted(found.features - found.covered - refused_features)
    listing["none"] = {
        place: dict(sorted(names.items())) for place, names in sorted(listing["none"].items())
    }
    text = json.dumps(listing, ensure_ascii=False, indent=1) + "\n"
    atomic_write_bytes(root / LIST, text.encode("utf-8"))
    look.cache_clear()


# --- ids no code uses ----------------------------------------------------------------------------------------------


def unused(root: Path = ROOT) -> list[str]:
    """Ids that no screen shows. An idea page (``where`` starts with "Everywhere") needs no place, nor does a page that
    ``covers`` a feature."""

    texts = []
    for tree, ending in (
        ("src/gui", "*.py"),
        ("src/gui_v2", "*.py"),
        ("src/app", "*.py"),
        (PAGES, "*.js"),
    ):
        for path in (root / tree).rglob(ending):
            if path.parent != root / PAGES / "help":
                texts.append(path.read_text(encoding="utf-8-sig"))
    code, seen = "\n".join(texts), look(root)
    explained = {key for _area, key in _phone_keys(load_pages(root / "help").values())}
    described = {
        one.name.removeprefix(DESCRIBED) for one in seen.controls if one.name.startswith(DESCRIBED)
    }

    def named(one: str) -> bool:
        return one in seen.used or (one in code and any(f"{q}{one}{q}" in code for q in "\"'`"))

    found = []
    for page in load_pages(root / "help").values():
        if str(page.header["where"]).startswith("Everywhere"):
            continue
        rows = [page.header, *(page.header.get("settings") or [])]
        shown = [
            named(row["id"]) or bool(explained & described & set(row.get("phone_keys") or []))
            for row in rows
        ]
        # A page is reached through any of its settings, and a setting only through itself.
        found += [row["id"] for row, used in zip(rows[1:], shown[1:], strict=True) if not used]
        if not any(shown) and not page.header.get("covers"):
            found.append(page.id)
    return sorted(found)
