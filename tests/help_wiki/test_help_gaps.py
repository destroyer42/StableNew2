"""HELP-WIKI HW-2: a new or changed setting or feature needs help, and the list of old gaps only gets shorter.

Each test changes a small tree of its own: one PC panel, one phone form and one page, committed as the merge base.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from src.help_wiki import checks, gaps, links
from src.help_wiki.controls import ROOT
from src.help_wiki.pages import load_pages
from src.help_wiki.phone import CHIPS, GENERIC, PAGES, PhoneScan

PANEL = "src/gui/panel.py"
FORM = f"{PAGES}/features/form.js"
PAGE = "help/video/strength.md"
PANEL_TEXT = """
from tkinter import ttk

class Panel:
    def build(self, parent):
        ttk.Label(parent, text="Amount").pack()
        self.amount = ttk.Spinbox(parent, from_=1, to=9, increment=1, textvariable=self.amount_var)
        self.strength = ttk.Entry(parent, textvariable=self.strength_var)
        attach_help(self.strength, "video.strength")
"""
FORM_TEXT = """
import { el } from "../core/dom.js";
export const SCREEN = { pattern: "#/form" };
export function form() {
  return el("input", { type: "number", min: "1", max: "5", "aria-label": "Rounds" });
}
"""
PAGE_TEXT = """---
id: video.strength
name: Strength
where: Video
what: How strong it is.
checked: "2026-12-24"
draft: true
---
"""


def git(root: Path, *args: str) -> None:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.autocrlf=false")
    subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True)


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def change(root: Path, name: str, old: str, new: str) -> None:
    text = (root / name).read_text(encoding="utf-8")
    assert old in text
    write(root, name, text.replace(old, new, 1))


def listing(root: Path) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((root / gaps.LIST).read_text(encoding="utf-8"))
    return found


def said(root: Path) -> list[str]:
    gaps.look.cache_clear()
    return gaps.problems(root)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A tree whose gaps are listed, on ``main``, with a branch checked out."""

    root = tmp_path / "repo"
    write(root, PANEL, PANEL_TEXT)
    write(root, FORM, FORM_TEXT)
    write(root, PAGE, PAGE_TEXT)
    git(tmp_path, "init", "-q", "-b", "main", str(root))
    gaps.look.cache_clear()
    gaps.rewrite(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    git(root, "checkout", "-qb", "work")
    assert said(root) == []
    return root


def test_the_list_holds_todays_gaps(tree: Path) -> None:
    lines = listing(tree)["gaps"]
    assert [line.partition(": ")[0] for line in lines[PANEL]] == ["Spinbox amount_var"]
    assert "from 1; to 9" in lines[PANEL][0]
    assert len(lines[FORM]) == 1 and "Rounds" in lines[FORM][0]
    assert "screen:#/form" in listing(tree)["features"]


@pytest.mark.parametrize(
    ("name", "old", "new", "setting"),
    [
        (
            PANEL,
            "        self.strength = ",
            "        ttk.Checkbutton(parent, variable=self.fast_var).pack()\n        self.strength = ",
            "Checkbutton fast_var",
        ),
        (
            FORM,
            "  return el(",
            '  el("input", { type: "number", "aria-label": "Pause" });\n  return el(',
            "Pause",
        ),
    ],
)
def test_a_new_setting_without_help_fails(
    tree: Path, name: str, old: str, new: str, setting: str
) -> None:
    change(tree, name, old, new)
    (line,) = said(tree)
    assert line.startswith(f"{name}: the setting ")
    assert setting in line and "is new and has no help" in line
    assert "write its text in a page under help/" in line


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [(PANEL, "to=9", "to=12"), (PANEL, "increment=1", "increment=2"), (FORM, '"5"', '"6"')],
)
def test_a_changed_setting_of_the_list_fails_until_it_has_help(
    tree: Path, name: str, old: str, new: str
) -> None:
    change(tree, name, old, new)
    assert any("changed and has no help yet" in line for line in said(tree))
    gaps.rewrite(tree)
    (line,) = said(tree)
    assert "is new and has no help" in line


def test_moving_code_or_changing_a_label_or_colour_is_no_change(tree: Path) -> None:
    change(tree, PANEL, 'text="Amount"', 'text="How many", foreground="red"')
    change(tree, PANEL, "from_=1,", 'width=7, style="Dark.TSpinbox", from_=1,')
    (tree / "src/gui/views").mkdir()
    (tree / PANEL).rename(tree / "src/gui/views/other.py")
    assert said(tree) == []


def test_the_list_cannot_grow(tree: Path) -> None:
    change(tree, PANEL, "to=9", "to=12")
    given = listing(tree)
    given["gaps"][PANEL] = [line.replace("to 9", "to 12") for line in given["gaps"][PANEL]]
    write(tree, gaps.LIST, json.dumps(given))
    (line,) = said(tree)
    assert "was added to the list, which may only get shorter" in line


def test_a_feature_cannot_be_added_to_the_list(tree: Path) -> None:
    change(tree, FORM, "export function", 'const NEXT = { pattern: "#/next" };\nexport function')
    (line,) = said(tree)
    assert line.startswith("screen:#/next is new and has no help") and "covers:" in line
    given = listing(tree)
    given["features"].append("screen:#/next")
    write(tree, gaps.LIST, json.dumps(given))
    (line,) = said(tree)
    assert "'screen:#/next' was added to the list" in line


def test_a_page_that_covers_the_feature_is_enough(tree: Path) -> None:
    change(tree, FORM, '"#/form"', '"#/next"')
    change(tree, PAGE, "where:", 'covers: ["screen:#/next"]\nwhere:')
    (line,) = said(tree)
    assert "'screen:#/form' has a page now or is gone" in line
    gaps.rewrite(tree)
    assert said(tree) == []
    change(tree, PAGE, "#/next", "#/nothing")
    assert "a page covers screen:#/nothing, which does not exist" in said(tree)


def test_help_takes_the_line_out_of_the_list(tree: Path) -> None:
    change(
        tree, PAGE, "---\n", "---\nsettings:\n- {id: video.amount, name: Amount, what: How many.}\n"
    )
    change(
        tree,
        PANEL,
        "        self.strength = ",
        '        attach_help(self.amount, "video.amount")\n        self.strength = ',
    )
    (line,) = said(tree)
    assert "has help now, changed or is gone: run python tools/help_wiki.py gaps" in line
    gaps.rewrite(tree)
    assert said(tree) == []
    assert PANEL not in listing(tree)["gaps"]


def test_a_reason_stands_for_help_and_moves_with_its_setting(tree: Path) -> None:
    change(tree, PANEL, "to=9", "to=12")
    given = listing(tree)
    given["none"] = {PANEL: {"Spinbox amount_var": "Its name says it all"}}
    write(tree, gaps.LIST, json.dumps(given))
    gaps.look.cache_clear()
    gaps.rewrite(tree)
    assert said(tree) == []
    (tree / PANEL).rename(tree / "src/gui/other.py")
    assert said(tree) == []
    given = listing(tree)
    given["none"][PANEL] = {"Spinbox amount_var": " ", "Entry gone_var": "Its name says it all"}
    write(tree, gaps.LIST, json.dumps(given))
    text = "\n".join(said(tree))
    assert "needs a short reason for 'Spinbox amount_var'" in text
    assert "'none' names 'Entry gone_var', which is no setting without help" in text


def test_a_page_no_code_uses_fails(tree: Path) -> None:
    change(tree, PANEL, 'attach_help(self.strength, "video.strength")', "self.strength.pack()")
    assert "help page video.strength: no code uses this id" in said(tree)
    change(tree, PAGE, "where: Video", "where: Everywhere")
    assert not any("no code uses this id" in line for line in said(tree))


def test_the_first_list_may_hold_only_what_the_base_already_had(tree: Path) -> None:
    git(tree, "checkout", "-q", "main")
    (tree / gaps.LIST).unlink()
    git(tree, "commit", "-qam", "before the list")
    git(tree, "checkout", "-qB", "work")
    change(tree, PANEL, "to=9", "to=12")
    gaps.look.cache_clear()
    gaps.rewrite(tree)
    (line,) = said(tree)
    assert "Spinbox amount_var" in line and "is new and has no help" in line
    assert FORM in listing(tree)["gaps"]


def test_pages_over_the_budget_are_said_and_fail_nothing(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert checks.size_note(tree) == ""
    size = len(PAGE_TEXT)
    monkeypatch.setattr(checks, "TOTAL_BYTES", size)
    write(tree, PAGE, PAGE_TEXT + "More words.\n")
    note = checks.size_note(tree)
    assert f"over their budget of {size}" in note and "fails nothing" in note
    assert f"{PAGE} +" in note
    monkeypatch.setattr(checks, "TOTAL_BYTES", 1)
    assert checks.problems() == []


def test_the_scan_still_knows_the_phones_own_builders() -> None:
    made = {place for place, _name in PhoneScan(ROOT, set()).makers}
    assert CHIPS[0] in made
    assert all((ROOT / PAGES / name).is_file() for name in GENERIC)


def test_links_asks_each_address_and_fails_only_for_a_page_that_is_gone(tree: Path) -> None:
    urls = {f"https://example.org/{name}": name for name in ("fine", "gone", "shut", "away")}
    text = "".join(f"\n- [{name}]({url})" for url, name in urls.items())
    write(tree, PAGE, f"{PAGE_TEXT}\n## More\n{text}\n")
    status = {"fine": 200, "gone": 404, "shut": 403, "away": 0}
    asked: list[str] = []

    def get(url: str) -> int:
        asked.append(urls[url])
        return status[urls[url]]

    broken, unsure = links.check(load_pages(tree / "help"), get, wait_s=0)
    assert [line.split(" ")[0].rsplit("/", 1)[1] for line in broken] == ["away", "gone"]
    assert len(unsure) == 1 and "403" in unsure[0]
    assert sorted(asked) == ["away", "away", "fine", "gone", "shut", "shut"]


def test_a_question_to_a_site_is_a_plain_get_that_names_nobody(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = []

    def refuse(request: Any, timeout: float) -> None:
        seen.append(request)
        raise OSError

    monkeypatch.setattr(links.urllib.request, "urlopen", refuse)
    assert links.ask("https://example.org/") == 0
    (request,) = seen
    assert request.get_method() == "GET" and request.data is None
    assert set(request.headers) == {"User-agent", "Accept"}
    assert not any(word in str(request.headers).lower() for word in ("stablenew", "@", "github"))
