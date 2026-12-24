"""Finds the inputs of the phone pages by reading their JavaScript (HELP-WIKI HW-2).

An input is an ``el("input" | "select" | "textarea", ...)`` or a row of choice chips. When a function makes one with a
label it was given, each call of that function is an input of its own. The generic fields of ``core/fields.js`` are left
out: what they show is counted where the PC describes it (``controls.Scan.described``). Plain buttons are not settings.
"""

from __future__ import annotations

import hashlib
import posixpath
import re
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from src.help_wiki.controls import Control

PAGES = "services/review_gateway/review_gateway/static"
TREES = ("core", "features")
#: Draws what the PC describes.
GENERIC = frozenset({"core/fields.js"})
#: Choices made of buttons, which no ``el("input")`` shows.
CHIPS = ("features/clips/form.js", "chipRow")
HELPERS = frozenset({"helped", "withInfo"})
TAGS = frozenset({"input", "select", "textarea"})
_WORD = re.compile(r"[A-Za-z_$][\w$]*")
_NUMBER = re.compile(r"\d[\w.]*")
_REGEX = re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*")
_CLOSE = {"(": ")", "[": "]", "{": "}"}
_LIMITS = {"min": "from", "max": "to", "step": "step", "maxlength": "longest"}


@dataclass(frozen=True)
class Token:
    kind: str  # word, text, number, regex or mark
    text: str


def _template(text: str, at: int) -> int:
    """The end of the template string that starts at ``at``."""

    at += 1
    while at < len(text) and text[at] != "`":
        if text[at] == "\\":
            at += 1
        elif text.startswith("${", at):
            depth, at = 1, at + 2
            while at < len(text) and depth:
                if text[at] == "`":
                    at = _template(text, at)
                elif text[at] in "\"'":
                    at = _string(text, at)
                else:
                    depth += {"{": 1, "}": -1}.get(text[at], 0)
                    at += 1
            continue
        at += 1
    return at + 1


def _string(text: str, at: int) -> int:
    quote, at = text[at], at + 1
    while at < len(text) and text[at] != quote:
        at += 2 if text[at] == "\\" else 1
    return at + 1


def tokens(text: str) -> list[Token]:
    found: list[Token] = []
    at = 0
    while at < len(text):
        sign = text[at]
        if sign.isspace():
            at += 1
        elif text.startswith("//", at):
            at = (text.find("\n", at) + 1) or len(text)
        elif text.startswith("/*", at):
            at = (text.find("*/", at) + 2) if "*/" in text[at:] else len(text)
        elif sign in "\"'`":
            end = _template(text, at) if sign == "`" else _string(text, at)
            found.append(Token("text", text[at + 1 : end - 1]))
            at = end
        elif match := _WORD.match(text, at) or _NUMBER.match(text, at):
            found.append(Token("number" if sign.isdigit() else "word", match[0]))
            at = match.end()
        elif sign == "/" and _starts_regex(found) and (match := _REGEX.match(text, at)):
            found.append(Token("regex", match[0]))
            at = match.end()
        else:
            mark = next((one for one in ("...", "=>") if text.startswith(one, at)), sign)
            found.append(Token("mark", mark))
            at += len(mark)
    return found


def _starts_regex(found: list[Token]) -> bool:
    if not found:
        return True
    last = found[-1]
    return last.text in ("return", "=>") or (
        last.kind == "mark" and last.text not in (")", "]", "}")
    )


@dataclass
class Function:
    name: str
    params: tuple[str, ...]
    start: int
    end: int


class Page:
    """One JavaScript file as tokens, with its brackets paired."""

    def __init__(self, place: str, text: str) -> None:
        self.place = place
        self.tokens = tokens(text)
        self.pair: dict[int, int] = {}
        self.opener: dict[int, int] = {}
        self.inside: dict[int, int] = {}
        held: list[int] = []
        for at, one in enumerate(self.tokens):
            if one.kind == "mark" and one.text in _CLOSE.values() and held:
                self.pair[held[-1]] = at
                self.opener[at] = held.pop()
            if held:
                self.inside[at] = held[-1]
            if one.kind == "mark" and one.text in _CLOSE:
                held.append(at)
        self.functions = [one for one in self._functions() if one.name]
        self.assigned = list(self._assigned())
        self.imports = self._imports()
        self.constants = {
            name: (start, end) for name, start, end in self.assigned if name.isupper()
        }

    def text(self, at: int) -> str:
        """The word or mark at ``at``; a text in quotes gives nothing."""

        inside = 0 <= at < len(self.tokens) and self.tokens[at].kind != "text"
        return self.tokens[at].text if inside else ""

    def stop(self, at: int) -> int:
        """Where the expression that starts at ``at`` stops: a ``;``, a ``,`` or the bracket around it."""

        while at < len(self.tokens):
            if at in self.pair:
                at = self.pair[at]
            elif self.text(at) in (";", ",", ")", "]", "}"):
                return at
            at += 1
        return at

    def _imports(self) -> dict[str, tuple[str, str]]:
        """Name used here -> the file it comes from and its name there (also for ``export { a } from ...``)."""

        found = {}
        for at, end in self.pair.items():
            if (
                self.text(at) != "{"
                or self.text(at - 1) not in ("import", "export")
                or self.text(end + 1) != "from"
            ):
                continue
            place = posixpath.normpath(
                posixpath.join(posixpath.dirname(self.place), self.tokens[end + 2].text)
            )
            for first, stop in self.arguments(at):
                found[self.text(stop - 1)] = (place, self.text(first))
        return found

    def _params(self, start: int, end: int) -> tuple[str, ...]:
        return tuple(
            self.text(at)
            for at in range(start + 1, end)
            if self.inside.get(at) == start
            and self.tokens[at].kind == "word"
            and self.text(at - 1) in ("(", ",", "...")
        )

    def _functions(self) -> Iterator[Function]:
        for at in range(len(self.tokens)):
            if self.text(at) == "function" and self.pair.get(at + 2) and self.text(at + 2) == "(":
                closed = self.pair[at + 2]
                end = self.pair.get(closed + 1, closed)
                yield Function(self.text(at + 1), self._params(at + 2, closed), at, end)
            elif self.text(at) == "=>":
                closed = at - 1
                opened = self.opener.get(closed, closed)
                before = opened - 2 if self.text(opened - 1) == "async" else opened - 1
                name = self.text(before - 1) if self.text(before) in ("=", ":") else ""
                params = self._params(opened, closed) if opened != closed else (self.text(closed),)
                body = self.text(at + 1) == "{"
                yield Function(
                    name, params, opened, self.pair[at + 1] if body else self.stop(at + 1)
                )

    def _assigned(self) -> Iterator[tuple[str, int, int]]:
        for at in range(len(self.tokens) - 2):
            if (
                self.text(at + 1) == "="
                and self.text(at + 2) != "="
                and self.tokens[at].kind == "word"
            ):
                yield self.text(at), at + 2, self.stop(at + 2)

    def around(self, at: int) -> list[Function]:
        """The named functions around a token, the nearest first."""

        found = [one for one in self.functions if one.start <= at <= one.end]
        return sorted(found, key=lambda one: -one.start)

    def calls(self, names: Collection[str]) -> Iterator[tuple[str, int, int]]:
        for at, one in enumerate(self.tokens):
            if one.kind == "word" and one.text in names and self.text(at + 1) == "(":
                if self.text(at - 1) not in ("function", ".") and at + 1 in self.pair:
                    yield one.text, at, self.pair[at + 1]

    def arguments(self, opened: int) -> list[tuple[int, int]]:
        found, at, end = [], opened + 1, self.pair[opened]
        while at < end:
            stop = self.stop(at)
            found.append((at, stop))
            at = stop + 1
        return found

    def properties(self, start: int, _end: int = 0) -> dict[str, tuple[int, int]]:
        """The ``name: value`` pairs written directly in the ``{ ... }`` at ``start``."""

        found: dict[str, tuple[int, int]] = {}
        if self.text(start) != "{" or start not in self.pair:
            return found
        for first, stop in self.arguments(start):
            named = self.text(first + 1) == ":"
            found[self.tokens[first].text] = (first + 2, stop) if named else (first, stop)
        return found

    def words(self, start: int, end: int) -> set[str]:
        return {one.text for one in self.tokens[start:end] if one.kind == "word"}

    def texts(self, start: int, end: int) -> list[str]:
        return [one.text for one in self.tokens[start:end] if one.kind == "text"]

    def named(self, start: int) -> set[str]:
        """What the value that starts at ``start`` is assigned to, also through ``... ? ... :`` and ``... &&``."""

        at = start - 1
        while at >= 0:
            at = self.opener.get(at, at)
            if self.text(at) == "=" and self.tokens[at - 1].kind == "word":
                return {self.text(at - 1)}
            if self.text(at) == ":" and self.text(at - 2) in ("{", ","):
                return {self.tokens[at - 1].text}
            if self.text(at) == "=" and self.text(at - 1) == "]":
                key = self.opener.get(at - 1, at) - 1  # ``boxes[name] = el(...)``
                return {self.text(key)}
            if self.text(at) in (";", ",", "(", "[", "{", "=>", "return"):
                break
            at -= 1
        return set()


#: A function of the phone pages: its file and its name.
Key = tuple[str, str]


@dataclass
class Site:
    """A call that makes an input: its first and last token, and what its result is assigned to."""

    page: Page
    start: int
    end: int
    tag: str
    maker: Key | None = None
    names: set[str] = field(default_factory=set)


class PhoneScan:
    """The inputs of the phone pages under ``root``; ``ids`` are the help ids that exist."""

    def __init__(self, root: Path, ids: Collection[str]) -> None:
        self.ids = ids
        self.pages: list[Page] = []
        for tree in TREES:
            for path in sorted((root / PAGES / tree).rglob("*.js")):
                place = path.relative_to(root / PAGES).as_posix()
                self.pages.append(Page(place, path.read_text(encoding="utf-8")))
        self.by_place = {page.place: page for page in self.pages}
        self.called: dict[Key, list[tuple[Page, int, int]]] = {}
        for page in self.pages:
            for name, at, end in page.calls(
                {one.name for one in page.functions} | set(page.imports)
            ):
                if key := self._resolved(page, name):
                    self.called.setdefault(key, []).append((page, at, end))
        #: A function that makes an input, and the place of the label among its arguments.
        self.makers: dict[Key, int] = {CHIPS: 0} if CHIPS in self.called else {}
        self.sites = self._sites()

    def _resolved(self, page: Page, name: str) -> Key | None:
        """The file and name of the function that ``name`` means in this file."""

        for _ in range(4):
            if any(one.name == name for one in page.functions):
                return page.place, name
            place, name = page.imports.get(name, ("", ""))
            if place not in self.by_place:
                return None
            page = self.by_place[place]
        return None

    def _raw(self) -> Iterator[Site]:
        for page in self.pages:
            if page.place in GENERIC:
                continue
            for _name, at, end in page.calls({"el"}):
                first = page.arguments(at + 1)[0]
                tags = [one for one in page.texts(*first) if one in TAGS]
                if tags:
                    yield Site(page, at, end, "textarea" if "textarea" in tags else tags[0])

    def _label(self, site: Site) -> tuple[int, int] | None:
        """The tokens that say what the input is called."""

        given = site.page.arguments(site.start + 1)
        if site.maker:
            place = self.makers[site.maker]
            return given[place] if place < len(given) else None
        found = site.page.properties(*given[1]) if len(given) > 1 else {}
        return next(
            (found[one] for one in ("aria-label", "hook", "placeholder", "name") if one in found),
            None,
        )

    def _sites(self) -> list[Site]:
        waiting, found, seen = list(self._raw()), [], set()
        for key in self.makers:
            waiting += [Site(*one, key[1], key) for one in self.called[key]]
        while waiting:
            site = waiting.pop()
            if (site.page.place, site.start) in seen:
                continue
            seen.add((site.page.place, site.start))
            maker = self._maker(site)
            if maker is None:
                site.names = site.page.named(site.start)
                found.append(site)
            elif maker[0] not in self.makers:
                self.makers[maker[0]] = maker[1]
                waiting += [Site(*one, maker[0][1], maker[0]) for one in self.called[maker[0]]]
        return found

    def _maker(self, site: Site) -> tuple[Key, int] | None:
        """The function around this input that is given its label, when the label is one of its arguments."""

        label = self._label(site)
        if label is None or label[1] - label[0] != 1:
            return None
        one = site.page.tokens[label[0]]
        start = re.match(r"\$\{(\w+)\}", one.text) if one.kind == "text" else None
        word = start[1] if start else one.text if one.kind == "word" else ""
        for function in site.page.around(site.start):
            if word in function.params:
                key = (site.page.place, function.name)
                return (key, function.params.index(word)) if key in self.called else None
        return None

    # --- help -------------------------------------------------------------------------------------------------

    def _explains(self, page: Page, span: tuple[int, int]) -> bool:
        """Whether an id argument names a page: a text, or a table of ids in the same file."""

        said = page.texts(*span)
        for word in page.words(*span) & set(page.constants):
            said += page.texts(*page.constants[word])
        return bool(said) and all(one in self.ids for one in said)

    def _helped(self, page: Page, start: int, names: set[str], depth: int = 0) -> bool:
        around = page.around(start)
        first, last = (around[-1].start, around[-1].end) if around else (0, len(page.tokens))
        known = set(names)
        for name, begin, end in page.assigned:
            # ``const row = field("Seed", seed.node)`` and then ``helped(row, ...)``.
            if first <= begin <= last and page.text(begin) in ("field", "el"):
                if begin <= start < end or known & page.words(begin, end):
                    known.add(name)
        for _name, at, end in page.calls(HELPERS):
            given = page.arguments(at + 1)
            if len(given) > 1 and self._explains(page, given[1]):
                if at < start < end or (first <= at <= last and known & page.words(*given[0])):
                    return True
        # An input that a function makes and hands back is explained where it is called: everywhere, to count.
        calls = self.called.get((page.place, around[0].name), []) if around and depth < 2 else []
        return bool(calls) and all(
            self._helped(other, at, other.named(at), depth + 1) for other, at, _end in calls
        )

    # --- the list ---------------------------------------------------------------------------------------------

    @staticmethod
    def _said(page: Page, span: tuple[int, int]) -> str:
        texts = page.texts(*span)
        return (
            " ".join(re.sub(r"\$\{.*?\}+", "", texts[0]).split())[:60].strip(". ") if texts else ""
        )

    def _choices(self, page: Page, span: tuple[int, int], depth: int = 0) -> list[str]:
        """The texts and numbers written in a list of choices, and in the constants it names."""

        found: list[str] = []
        for at in range(*span):
            one = page.tokens[at]
            if one.kind == "word" and one.text in page.constants and depth < 4:
                found += self._choices(page, page.constants[one.text], depth + 1)
            elif one.kind == "number" or (one.kind == "text" and page.text(at - 1) != "("):
                found.append(one.text)
        return found

    def _offers(self, site: Site) -> str:
        page, given = site.page, site.page.arguments(site.start + 1)
        said: list[str] = []
        listed: list[str] = []
        if site.maker:
            for place, span in enumerate(given):
                if place != self.makers[site.maker] and "=>" not in {
                    page.text(at) for at in range(*span)
                }:
                    listed += self._choices(page, span)
        else:
            found = page.properties(*given[1]) if len(given) > 1 else {}
            for key, name in _LIMITS.items():
                worth = self._choices(page, found[key]) if key in found else []
                said += [f"{name} {worth[0]}"] if len(worth) == 1 and "$" not in worth[0] else []
            if len(given) > 2 and site.tag == "select":
                listed = self._choices(page, given[2])
        # One input per row of a table: the table is part of what it offers.
        at = page.inside.get(site.start)
        while at is not None:
            header = page.words(max(0, at - 9), at)
            if header & {"map", "forEach", "flatMap", "of"}:
                for word in sorted(header & set(page.constants)):
                    listed += self._choices(page, page.constants[word])
            at = page.inside.get(at)
        if listed:
            text = ", ".join(listed)
            if len(text) > 70:
                text = f"{len(listed)} [{hashlib.sha256(text.encode()).hexdigest()[:8]}]"
            said.append(f"choices {text}")
        return "; ".join(said)

    def _kind(self, site: Site) -> str:
        given = site.page.arguments(site.start + 1)
        if site.tag == "input" and len(given) > 1:
            found = site.page.properties(*given[1])
            return (self._said(site.page, found["type"]) if "type" in found else "") or "input"
        return site.tag

    def controls(self) -> list[Control]:
        found = []
        for site in self.sites:
            label = self._label(site)
            around = site.page.around(site.start)
            name = self._said(site.page, label) if label else ""
            name = name or next(iter(site.names), "") or (around[0].name if around else "")
            helped = self._helped(site.page, site.start, site.names)
            place = f"{PAGES}/{site.page.place}"
            found.append(
                Control(place, f"phone {self._kind(site)} {name}", self._offers(site), helped)
            )
        return sorted(found)
