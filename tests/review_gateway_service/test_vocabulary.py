"""PHONE-UX-16: one vocabulary. No retired word in a label, or in a text a module of the phone app holds.

Three status words plus "Needs you", and one word per thing: picture (not image), clip (not video), "the PC" (not
desktop, StableNew or gateway), "Edit prompt" (not Tweak), "Variations" (not variants or values). API fields, contract
keys, hooks and class names are not words on screen: a literal counts only when it reads as text (it holds a space or
starts with a capital), and only whole words match.
"""

from __future__ import annotations

import re
from typing import Any

from src.help_wiki.pages import HelpPage, load_pages
from tests.review_gateway_service.labels_file import AREA_DIR, STATIC_DIR, labels

RETIRED = re.compile(
    r"\b(images?|videos?|desktop|gateway|stablenew|tweak(ed)?|variants?|values?|sending|unsent|refused"
    r"|applied|not saved|waiting for (the )?pc)\b",
    re.IGNORECASE,
)

#: The real exceptions, by exact text: product and model names, and a group name the PC supplies.
ALLOWED = (
    "StableNew Review",
    "Z-Image",
    "Qwen-Image",
    "X-Review-Gateway",
    "Tweaked prompts",
    "Video Workflow",  # the PC screen's own title, which the help pages name
    "Clip variants",  # the PC supplies this batch name (clip_assembly.GROUP_NAME); isVariant() matches on it
    # CSS selectors, element names and class lists: never shown.
    "img, video",
    "VIDEO",
    "muted tweak-notes",
    "muted variant-state",
    "variants ${mode}",
    "actions variant-all",
    "muted recipe-values",
    "clips.vary-value-${n + 1}-${half}",
)

_LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"|\'((?:[^\'\\\n]|\\.)*)\'|`((?:[^`\\]|\\.)*)`')
_SKIPPED = re.compile(r"^\s*(//|/\*|\*|import\b|export \*)")
_TRAILING = re.compile(r"\s//\s.*$")


_QUOTED = r"(?:\"([^\"\\\n]*)\"|'([^'\\\n]*)'|`([^`\\\n]*)`)"
#: A noun handed to a count helper (plural(n, "job")) is shown on screen, even as one bare lowercase word.
_HELPER_NOUNS = re.compile(
    r"\b(?:plural|pluralize|countLabel|countOf|countText)\w*\([^\"'`;]*?,\s*"
    + _QUOTED
    + r"(?:\s*,\s*"
    + _QUOTED
    + r")?"
)


def retired_word(text: str) -> str | None:
    for allowed in ALLOWED:
        text = text.replace(allowed, "")
    found = RETIRED.search(re.sub(r"\$\{[^}]*\}|\{\w+\}", "", text))
    return found.group(0) if found else None


def _label_values(node: Any, key: str = ""):
    if isinstance(node, dict):
        for name, child in node.items():
            yield from _label_values(child, f"{key}.{name}" if key else name)
    else:
        yield key, node


def _module_texts(source: str):
    for number, line in enumerate(source.splitlines(), 1):
        if _SKIPPED.match(line):
            continue
        for match in _LITERAL.finditer(_TRAILING.sub("", line)):
            text = next(group for group in match.groups() if group is not None)
            if text in ALLOWED:
                continue
            if " " in text.strip() or text[:1].isupper():
                yield number, text


def _helper_nouns(source: str):
    # The whole file at once, so a call written over several lines counts too; the line is the noun's own.
    code = "\n".join(
        "" if _SKIPPED.match(line) or "const plural" in line else _TRAILING.sub("", line)
        for line in source.splitlines()
    )
    for match in _HELPER_NOUNS.finditer(code):
        for group, text in enumerate(match.groups(), 1):
            if text:
                yield code.count("\n", 0, match.start(group)) + 1, text


def _draft_words(pages: dict[str, HelpPage]) -> set[str]:
    """Names and texts of help pages still marked draft: old PC words moved unchanged, until each page is rewritten."""

    return {
        text
        for page in pages.values()
        if page.header.get("draft") is True
        for entry in (page.entry, *page.settings)
        for text in (entry.name, *entry.lines)
    }


def test_no_label_holds_a_retired_word() -> None:
    bad = [f"{key}: {text}" for key, text in _label_values(labels()) if retired_word(text)]
    assert bad == []


def test_no_module_holds_a_retired_word_in_a_text() -> None:
    paths = [
        p
        for p in sorted(STATIC_DIR.rglob("*.js"))
        if p.name != "labels.js" and AREA_DIR not in p.parents
    ]
    assert len(paths) > 100
    drafts = _draft_words(load_pages())
    bad = [
        f"{path.relative_to(STATIC_DIR).as_posix()}:{number}: {text}"
        for path in paths
        for number, text in [
            *_module_texts(path.read_text(encoding="utf-8")),
            *_helper_nouns(path.read_text(encoding="utf-8")),
        ]
        if retired_word(text) and not (path.parent == STATIC_DIR / "help" and text in drafts)
    ]
    assert bad == []


def test_only_a_draft_help_page_may_keep_old_words() -> None:
    pages = load_pages()
    finished = {key: page for key, page in pages.items() if not page.header.get("draft")}
    assert finished
    assert _draft_words(finished) == set()


def test_the_guard_reads_words_not_identifiers() -> None:
    assert retired_word("Delete this image?") == "image"
    assert retired_word("waiting for PC") == "waiting for PC"
    assert retired_word("img2img of the picture") is None
    assert retired_word("{value} of ${values.length}") is None
    assert list(_module_texts('send("image_id", "clip-variants"); // the old video')) == []


def test_a_banned_noun_only_through_the_count_helper_is_caught() -> None:
    bad = 'text: `${plural(count, "image")} left`;\ntoast(plural(n, "video", "videos"));'
    nouns = [text for _, text in _helper_nouns(bad)]
    assert nouns == ["image", "video", "videos"]
    assert [text for text in nouns if retired_word(text)] == nouns
    assert list(_module_texts('plural(count, "image")')) == []  # the old guard never saw it


def test_a_banned_noun_in_a_call_over_several_lines_is_caught() -> None:
    bad = 'toast(\n  plural(\n    items.length, // how many\n    "image",\n    "images",\n  ),\n);'
    assert list(_helper_nouns(bad)) == [(4, "image"), (5, "images")]
    split = 'countOf(n, "video");\ncountText(\n  n,\n  "clip",\n);'
    assert list(_helper_nouns(split)) == [(1, "video"), (4, "clip")]
    assert list(_helper_nouns('countText(lane);\nsend(a, "image");')) == []


def test_an_allowed_noun_through_the_count_helper_passes() -> None:
    ok = 'plural(count, "picture"); plural(n, "summary", "summaries"); plural(x, ...(u || ["fix", "fixes"]))'
    nouns = [text for _, text in _helper_nouns(ok)]
    assert nouns[:3] == ["picture", "summary", "summaries"]
    assert [text for text in nouns if retired_word(text)] == []
