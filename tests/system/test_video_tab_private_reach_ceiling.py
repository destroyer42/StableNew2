"""AUDIT-28A: the number of private reaches into the Video Workflow tab from tests may not grow.

A "reach" is ``tab._name``, ``panel._name`` or ``frame._name`` in a test file that imports ``VideoWorkflowTabFrameV2``,
``video_workflow_tab_frame_v2`` or ``make_video_313``.  Tests go through ``tests/helpers/video_tab_driver.py``
(``drive(tab).submit()``), the one place that names the tab's privates, so the later move of logic out of
the tab changes one helper instead of dozens of tests.
"""

from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
DRIVER = TESTS / "helpers" / "video_tab_driver.py"

# This ceiling may only go down.  Migrate more files to the driver and lower it; never raise it.
MAX_PRIVATE_REACHES = 287

_IMPORTS = ("VideoWorkflowTabFrameV2", "video_workflow_tab_frame_v2", "make_video_313")
_REACH = re.compile(r"\b(?:tab|panel|frame)\._[A-Za-z]")


def _reaches() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in sorted(TESTS.rglob("*.py")):
        if path == DRIVER or path == Path(__file__).resolve():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if not any(name in text for name in _IMPORTS):
            continue
        count = len(_REACH.findall(text))
        if count:
            found[path.relative_to(TESTS).as_posix()] = count
    return found


def test_private_reaches_into_the_video_tab_do_not_grow():
    found = _reaches()
    total = sum(found.values())
    worst = sorted(found.items(), key=lambda item: -item[1])[:5]
    assert total <= MAX_PRIVATE_REACHES, (
        f"{total} private reaches (tab._...) into the Video Workflow tab, ceiling "
        f"{MAX_PRIVATE_REACHES}; use tests/helpers/video_tab_driver.py. Most: {worst}"
    )
