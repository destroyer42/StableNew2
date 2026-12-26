"""Writes the help pages as the phone's static files, and the list of pages in ``help/README.md``.

The files are committed: the phone's deploy check compares the running page with a commit's files. One script per area
and one line per page, so changes to different pages do not collide.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from src.help_wiki.pages import HELP_DIR, HelpEntry, HelpPage, load_pages
from src.utils.atomic_io import atomic_write_bytes

STATIC_HELP = HELP_DIR.parent / "services/review_gateway/review_gateway/static/help"
INDEX_BEGIN = "<!-- pages:begin (python tools/help_wiki.py build) -->"
INDEX_END = "<!-- pages:end -->"
_NOTE = "// Generated from help/ by `python tools/help_wiki.py build`. Do not edit.\n"


def _short(entry: HelpEntry, data: Mapping[str, Any]) -> dict[str, Any]:
    keys = {"keys": list(data["phone_keys"])} if data.get("phone_keys") else {}
    return {"id": entry.id, "name": entry.name, "lines": list(entry.lines), **keys}


def page_data(page: HelpPage) -> dict[str, Any]:
    """What the phone needs of a page, in the order its sheet shows it."""

    header = page.header
    draft = {"draft": True} if header.get("draft") is True else {}
    return {
        **_short(page.entry, header),
        **draft,
        "settings": [
            _short(row, data)
            for row, data in zip(page.settings, header.get("settings") or [], strict=True)
        ],
        "blocks": [[kind, [list(span) for span in spans]] for kind, spans in page.blocks],
        "measured": [
            f"{row['value']}. {row['how']} ({row['date']})" for row in header.get("measured") or []
        ],
        "where": header["where"],
        "related": list(header.get("related") or []),
        "links": [[row["title"], row["url"]] for row in header.get("links") or []],
        "checked": header["checked"],
    }


def area_of(page_id: str) -> str:
    return page_id.split(".", 1)[0]


def phone_files(pages: Mapping[str, HelpPage]) -> dict[str, str]:
    """File name to text for everything under ``static/help/``."""

    areas: dict[str, list[HelpPage]] = defaultdict(list)
    for _id, page in sorted(pages.items()):
        areas[area_of(page.id)].append(page)
    files = {}
    for area, found in areas.items():
        rows = ""
        for page in found:
            data = json.dumps(page_data(page), ensure_ascii=False, separators=(",", ":"))
            rows += f"  {json.dumps(page.id)}: {data},\n"
        files[f"{area}.js"] = f"{_NOTE}\nexport const PAGES = {{\n{rows}}};\n"
    imports = "".join(f'import {{ PAGES as {area} }} from "./{area}.js";\n' for area in areas)
    spread = ", ".join(f"...{area}" for area in areas)
    files["index.js"] = f"{_NOTE}\n{imports}\nexport const HELP = {{ {spread} }};\n"
    return files


def readme_text(current: str, pages: Mapping[str, HelpPage]) -> str:
    before, rest = current.split(INDEX_BEGIN, 1)
    after = rest.split(INDEX_END, 1)[1]
    rows = "".join(
        f"- [{page.entry.name}]({page.path.parent.name}/{page.path.name}): {page.header['what']}\n"
        for _id, page in sorted(pages.items())
    )
    return f"{before}{INDEX_BEGIN}\n\n{rows}\n{INDEX_END}{after}"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.is_file() else ""


def stale(root: Path = HELP_DIR, static: Path = STATIC_HELP) -> list[str]:
    """The built files that differ from a fresh build, are missing, or belong to no area any more."""

    pages = load_pages(root)
    wanted = phone_files(pages)
    problems = [name for name, text in wanted.items() if _read(static / name) != text]
    problems += [path.name for path in static.glob("*") if path.name not in wanted]
    readme = _read(root / "README.md")
    if readme != readme_text(readme, pages):
        problems.append("README.md")
    return sorted(problems)


def build(root: Path = HELP_DIR, static: Path = STATIC_HELP) -> None:
    pages = load_pages(root)
    wanted = phone_files(pages)
    static.mkdir(parents=True, exist_ok=True)
    for path in static.glob("*.js"):
        if path.name not in wanted:
            path.unlink()
    for name, text in wanted.items():
        atomic_write_bytes(static / name, text.encode("utf-8"))
    readme = root / "README.md"
    atomic_write_bytes(readme, readme_text(_read(readme), pages).encode("utf-8"))
