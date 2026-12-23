"""The video journeys name only widgets and workflow versions that still exist.

The journeys themselves need a Windows display and are not run by hosted CI, so a renamed widget or a new workflow
version used to go unnoticed.  These checks read source text and the workflow catalogue only.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tools" / "operator_journey" / "golden"
VIEWS = ROOT / "src" / "gui" / "views"


def _read(paths: list[Path]) -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


def _used(files: tuple[str, ...], owner: str) -> set[str]:
    """Attribute names the journey ``files`` read from the object they call ``owner``."""

    return set(re.findall(rf"\b{owner}\.([A-Za-z_]\w*)", _read([GOLDEN / name for name in files])))


def _missing(names: set[str], source: str) -> list[str]:
    """Names that ``source`` neither assigns on ``self``/``tab`` nor defines as a method."""

    return sorted(
        name
        for name in names
        if not name.startswith("winfo_")  # Tk's own
        and not re.search(rf"\b(?:self|tab)\.{name}\b\s*(?::[^=\n]+)?=(?!=)|\bdef {name}\(", source)
    )


@pytest.mark.parametrize(
    ("files", "owner", "sources"),
    [
        (
            ("vid01.py", "vid02.py", "vid02_offline.py", "vid03.py", "gui.py"),
            "tab",
            "video_workflow*.py",
        ),
        (("narrow.py",), "video_workflow_tab", "video_workflow*.py"),
        (("vid02.py", "vid02_offline.py"), "panel", "video_workflow_motion_*panel_v2.py"),
        (("gui.py",), "library", "video_workflow_motion_library_panel_v2.py"),
        (("vid02.py", "gui.py"), "clip_grid", "../widgets/motion_clip_grid_v2.py"),
    ],
)
def test_video_journeys_name_widgets_that_exist(
    files: tuple[str, ...], owner: str, sources: str
) -> None:
    used = _used(files, owner)
    assert used, f"the journeys no longer read anything from {owner!r}: update this test"
    assert _missing(used, _read(sorted(VIEWS.glob(sources)))) == []


def test_video_journeys_type_no_workflow_version() -> None:
    files = ("vid01.py", "vid02.py", "vid02_offline.py", "vid03.py", "rehearsal.py", "narrow.py")
    typed = {
        name: found
        for name in files
        if (found := re.findall(r"[\"']\d+\.\d+\.\d+[\"']", _read([GOLDEN / name])))
    }
    assert typed == {}, "read versions with golden.catalogue.picker_version"


def test_the_video_journey_workflow_is_offered_by_the_picker() -> None:
    from src.video.workflow_registry import build_default_workflow_registry
    from tools.operator_journey.golden.vid01 import WORKFLOW_ID, WORKFLOW_VERSION

    spec = build_default_workflow_registry().get(WORKFLOW_ID, WORKFLOW_VERSION)
    assert spec.governance_state == "approved"
