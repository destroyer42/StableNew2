"""HELP-WIKI HW-1: the help pages are well formed, true to the code, and built into the phone's files."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from src.help_wiki import as_dict, build, checks, find, get, page_of
from src.help_wiki.facts import fact
from src.help_wiki.pages import load_pages
from src.pipeline.adetailer_limits import ADETAILER_NUMBERS
from src.pipeline.adetailer_profiles import suggested_profile
from src.video.finishing_controls import NUMBER_KNOBS

DEFLICKER = Path("video/deflicker.md")
FINISHING_JS = build.STATIC_HELP.parent / "core/finishing.js"
STRENGTH = "facts: finishing.deflicker_strength"
BODY = "## What to expect"


@pytest.fixture
def pages(tmp_path: Path) -> Path:
    """A copy of ``help/`` to break."""

    root = tmp_path / "help"
    for path in checks.page_files():
        target = root / path.relative_to(checks.HELP_DIR)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def change(root: Path, old: str, new: str) -> None:
    path = root / DEFLICKER
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_the_pages_and_the_files_built_from_them_have_no_problem() -> None:
    assert checks.all_problems() == []


@pytest.mark.parametrize(
    ("old", "new", "said"),
    [
        (STRENGTH, f"{STRENGTH}\n    good_range: [1, 101]", "outside 0 to 100"),
        (STRENGTH, "facts: finishing.nothing", "no fact is called"),
        ("Added 8 to 13 seconds", "Added 8 to 15 seconds", "says 15"),
        ("about 40%, not", "about 60%, not", "says 60"),
        ("id: video.deflicker.threshold", "id: video.deflicker.strength", "is used 2 times"),
        ("related: [video.finishing", "related: [video.nothing", "video.nothing does not exist"),
        ("name: Deflicker\n", "nam: Deflicker\n", "nam"),
        ("name: Deflicker\n", "name: 5\n", "not of type"),
        (BODY, "### What to expect", "only ## headings"),
        (BODY, f"See C:/clips.\n\n{BODY}", "a drive letter"),
        (BODY, f"Ask me@example.com.\n\n{BODY}", "an e-mail address"),
        (BODY, f"{'x' * 4096}\n\n{BODY}", "at most 4096"),
    ],
)
def test_a_wrong_page_is_named(pages: Path, old: str, new: str, said: str) -> None:
    assert checks.problems(pages) == []

    change(pages, old, new)

    assert any(said in problem for problem in checks.problems(pages))


def test_a_broken_page_is_left_out_and_the_others_stay(pages: Path, caplog) -> None:
    (pages / DEFLICKER).write_text("---\nid: [\n---\n", encoding="utf-8")

    found = load_pages(pages)

    assert "video.deflicker" not in found and "video.smoothing" in found
    assert "deflicker.md" in caplog.text


def test_a_changed_page_makes_the_built_files_stale(pages: Path, tmp_path: Path) -> None:
    (pages / "README.md").write_text(f"{build.INDEX_BEGIN}\n{build.INDEX_END}\n", encoding="utf-8")
    static = tmp_path / "built"
    build.build(pages, static)
    assert build.stale(pages, static) == []

    change(pages, "Reduces quick changes", "Lowers quick changes")

    assert build.stale(pages, static) == ["README.md", "video.js"]


def test_the_range_and_default_come_from_the_code() -> None:
    for key, _label, low, high, _step, default in NUMBER_KNOBS:
        found = fact(f"finishing.{key}")
        assert found and (found.low, found.high, found.default) == (low, high, default)
    strength, deflicker = get("video.deflicker.strength"), get("video.deflicker")
    assert strength and strength.lines[-1] == "Default 1. From 0 to 100."
    assert deflicker and deflicker.lines[-1] == "Default: off."


#: An unfinished page: everything in ``what``, longer than a finished page may have.
DRAFT = f"""---
id: faces.example
name: Example
what: {"old words " * 17}
facts: adetailer.denoising
where: "PC: Pipeline tab."
draft: true
checked: "2026-12-24"
---
"""


def test_a_draft_may_be_long_and_a_finished_page_may_not(pages: Path) -> None:
    path = pages / "faces/example.md"
    path.write_text(DRAFT, encoding="utf-8")
    assert checks.problems(pages) == []

    path.write_text(DRAFT.replace("draft: true\n", ""), encoding="utf-8")

    said = checks.problems(pages)
    assert any("'when' is a required property" in problem for problem in said)
    assert any("what" in problem and "is too long" in problem for problem in said)


def test_a_draft_shows_its_old_text_alone(pages: Path) -> None:
    (pages / "faces/example.md").write_text(DRAFT, encoding="utf-8")

    draft = load_pages(pages)["faces.example"].entry

    assert draft.lines == (("old words " * 17).strip(),)


def test_no_shipped_page_is_a_draft() -> None:
    assert [key for key, page in load_pages().items() if page.header.get("draft")] == []


def test_the_adetailer_facts_are_the_cards_numbers() -> None:
    for row in ADETAILER_NUMBERS:
        face, hands = fact(f"adetailer.{row.key}"), fact(f"adetailer.hands.{row.key}")
        assert face and (face.low, face.high, face.step, face.default) == (
            row.low,
            row.high,
            row.step,
            row.face,
        )
        assert hands and hands.default == row.hands
    profile = suggested_profile("single")
    numbers = {row.key: row for row in ADETAILER_NUMBERS}
    for key, face_name, hands_name in (
        ("confidence", "adetailer_confidence", "adetailer_hands_confidence"),
        ("denoising", "adetailer_denoise", "adetailer_hands_denoise"),
        ("padding", "adetailer_padding", "ad_hands_padding"),
        ("mask_blur", "ad_mask_blur", "ad_hands_mask_blur"),
        ("dilate_erode", "ad_dilate_erode", "ad_hands_dilate_erode"),
        ("mask_min_ratio", "ad_mask_min_ratio", "ad_hands_mask_min_ratio"),
        ("mask_max_ratio", "ad_mask_max_ratio", "ad_hands_mask_max_ratio"),
    ):
        assert (profile[face_name], profile[hands_name]) == (numbers[key].face, numbers[key].hands)


def test_the_phone_is_told_that_a_page_is_a_draft(pages: Path) -> None:
    path = pages / "faces" / "example.md"
    path.write_text(DRAFT, encoding="utf-8")
    assert build.page_data(load_pages(pages)["faces.example"])["draft"] is True


def test_the_phone_file_holds_the_same_words_as_the_pc_reads() -> None:
    text = (build.STATIC_HELP / "video.js").read_text(encoding="utf-8")
    rows = dict(re.findall(r'^  "([\w.]+)": (\{.*\}),$', text, re.MULTILINE))
    assert {"video.deflicker", "video.smoothing", "video.clip_upscale", "video.finishing"} <= set(
        rows
    )
    for row in rows.values():
        data = json.loads(row)
        for one in (data, *data["settings"]):
            entry = get(one["id"])
            assert entry and one["lines"] == list(entry.lines)


def test_the_phone_file_names_the_keys_of_the_settings_a_page_explains() -> None:
    text = (build.STATIC_HELP / "video.js").read_text(encoding="utf-8")
    rows = dict(re.findall(r'^  "([\w.]+)": (\{.*\}),$', text, re.MULTILINE))
    deflicker = json.loads(rows["video.deflicker"])
    assert deflicker["keys"] == ["deflicker"]
    assert ["deflicker_strength"] in [row.get("keys") for row in deflicker["settings"]]


def test_every_id_the_phone_names_has_words() -> None:
    named = re.findall(r'"(video\.[\w.]+)"', FINISHING_JS.read_text(encoding="utf-8"))
    assert len(named) == 8
    assert all(get(one) for one in named)


def test_looking_up_and_searching() -> None:
    assert get("video.nothing") is None and as_dict("video.nothing") is None
    page, data = page_of("video.deflicker.strength"), as_dict("video.deflicker.strength")
    assert page and page.id == "video.deflicker"
    assert data and data["page"] == "video.deflicker"
    assert find("flicker")[0].id.startswith("video.deflicker")
    assert "video.clip_upscale" in [entry.id for entry in find("SeedVR2")]
    assert find("  ") == []


def test_the_help_and_the_limits_load_without_tk() -> None:
    code = "import sys, src.help_wiki, src.pipeline.adetailer_limits; sys.exit('tkinter' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=checks.HELP_DIR.parent).returncode == 0
