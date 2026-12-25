"""PHONE-CORE PC-2b: the swipe hint, the reason tags and the full-resolution viewer are styled by the triage's own file.

``test_feature_styles.py`` cannot see ``.tags``: other modules use the word, so it counts as shared there.
"""

from __future__ import annotations

from tests.review_gateway_service.test_feature_styles import selectors, styled

#: PHONE-UX-11: the picture that zooms where it is, and the half sheet the Info button opens.
OWN = {
    "hint",
    "tags",
    "viewer",
    "viewer-status",
    "viewer-caption",
    "viewer-close",
    "zoomable",
    "info-sheet",
}
#: Owner, 2026-11-29: an item's actions are in its workflow's sheet, opened from the band's second line (older PC) or
#: the chip row's button.
TOOLS = {"toolline", "tool-sheet", "tool-sheet-head"}
#: PHONE-UX-10: the picture that stands in while the large one loads, and the card a run ends on.
RUN_END = {"stand-in", "summary", "summary-card", "summary-counts"}
#: REVIEW-LANES LANES-C: the chip row is the triage's own; the chips in it are shared (core.css).
CHIP_ROW = {
    "chiprow",
    "chiprow-head",
    "chiprow-title",
    "chiprow-open",
    "chiprow-close",
    "chipline",
    "one",  # LANE-FREE: the row as one line
    "plain",  # PHONE-UX-08: a decision with nothing to ask, shown only in the decide screen's bar
    "chiprow-word",  # the decision in a word, and "lane" its colour when it went to a lane
    "lane",
}
#: PHONE-UX-07: the decide screen's five zones. The stage is the item screens' own (core.css).
ZONES = {
    "decide",
    "strip",
    "strip-position",
    "strip-progress",
    "strip-status",
    "tray",
    "whyline",  # the Delete reasons beside the lanes (DELETE-OWN-LANE)
    "last",
    "quiet",
}
#: Named only as context: where the row and the zones sit, and what they hold or give way to.
CONTEXT = {"stage", "chips", "note-line", "rescue", "selectbar"} | {
    "triage",
    "updating",
    "laneline",  # the tray holds the lane line; it is core.css's
    "muted",
    "refused",
    "undo-left",  # the countdown on Undo, core.css hides it elsewhere
    "left-handed",  # the page as Settings has it; the choices themselves turn in kit.css
    "info",  # the info panel is core.css's; in the sheet it is no band over the picture
    "sound-toggle",  # core.css's button; the full-size viewer puts it under its close button
}


def test_the_triage_stylesheet_has_the_rules_for_what_only_the_triage_draws() -> None:
    moved = set().union(*(styled(one) for one in selectors("features/triage/triage.css")))
    assert moved == OWN | TOOLS | CHIP_ROW | ZONES | CONTEXT | RUN_END | {
        "keep",
        "delete",
        "favorite",
    }  # the hint's three colours
    assert not [
        one
        for one in selectors("core/core.css")
        if styled(one) & (OWN | TOOLS | CHIP_ROW | ZONES | RUN_END)
    ]
