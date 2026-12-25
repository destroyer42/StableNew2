"""Every help id the phone's code names has a page, so no info button stays empty (HELP-GAPS-1)."""

from __future__ import annotations

import re
from pathlib import Path

from src.help_wiki import all_pages

STATIC = Path(__file__).resolve().parents[2] / "services/review_gateway/review_gateway/static"
ID = r'"((?:[a-z]+)(?:\.[a-z0-9_]+){1,3})"'
# Every quoted name in these areas is a help id; in other areas the same shape is a text label or a test marker.
AREA_ID = re.compile(r'"((?:image|faces|prompts|video|motion)(?:\.[a-z0-9_]+){1,3})"')
# A call that puts a button beside a control, whatever the area.
CALL = re.compile(r"\b(?:helped|withInfo|info)\(.*,\s*" + ID + r"\)")


def named_ids(root: Path) -> set[str]:
    found: set[str] = set()
    for path in root.rglob("*.js"):
        if path.parent.name == "help":
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            found.update(AREA_ID.findall(line))
            found.update(CALL.findall(line))
    return found


def test_every_help_id_the_phone_names_has_a_page() -> None:
    known = {entry.id for page in all_pages() for entry in (page, *page.settings)}
    named = named_ids(STATIC)

    assert "video.smoothing.method" in named  # the search still finds them
    assert sorted(named - known) == []
