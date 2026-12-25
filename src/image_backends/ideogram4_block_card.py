"""Recognise Ideogram 4.0's "blocked by safety filter" card from its pixels.

The model sometimes paints a grey card with one line of light text instead of the picture, and the run looks like a
success. This rule only recognises that card, so the job can say what happened; it changes no prompt and no model.

Every condition must hold, so a grey or foggy picture cannot be taken for the card. The limits are wide around what
the cards of 832x1216 runs measured (grey level 113-114, no colour, text 1 % of the pixels across 83 % of the width
and 3 % of the height, nothing else off the grey):

* one neutral mid grey: median level 90-140, mean colour (highest minus lowest channel) under 6;
* flat outside the middle: above and below the text's band (38 %-62 % of the height) at most 0.2 % of the pixels
  differ from that grey by more than 10 levels (fog, gradients, grain and scenery all exceed this);
* light text only: 0.2 %-6 % of the pixels are more than 40 levels lighter, under 0.1 % more than 25 levels darker;
* laid out as one centred line: at least 35 % of the width, at most 12 % of the height, centred within 8 % of the
  width and 5 % of the height.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

GREY_LEVELS = (90.0, 140.0)
MAX_COLOUR = 6.0
BAND = (0.38, 0.62)
FLAT_TOLERANCE = 10.0
MAX_OUTSIDE_SHARE = 0.002
TEXT_LIGHTER_BY = 40.0
TEXT_SHARE = (0.002, 0.06)
DARKER_BY = 25.0
MAX_DARK_SHARE = 0.001
MIN_TEXT_WIDTH = 0.35
MAX_TEXT_HEIGHT = 0.12
MAX_OFF_CENTRE_X = 0.08
MAX_OFF_CENTRE_Y = 0.05


def _is_card(pixels: Any) -> bool:
    import numpy as np

    height, width = pixels.shape[:2]
    luma = pixels.mean(axis=2)
    level = float(np.median(luma))
    if not GREY_LEVELS[0] <= level <= GREY_LEVELS[1]:
        return False
    if float((pixels.max(axis=2) - pixels.min(axis=2)).mean()) >= MAX_COLOUR:
        return False
    outside = np.ones(height, dtype=bool)
    outside[int(BAND[0] * height) : int(BAND[1] * height)] = False
    if float((np.abs(luma[outside] - level) > FLAT_TOLERANCE).mean()) > MAX_OUTSIDE_SHARE:
        return False
    if float((luma < level - DARKER_BY).mean()) > MAX_DARK_SHARE:
        return False
    text = luma > level + TEXT_LIGHTER_BY
    if not TEXT_SHARE[0] <= float(text.mean()) <= TEXT_SHARE[1]:
        return False
    rows, columns = np.nonzero(text)
    # Percentiles, so that a few stray light pixels do not decide where the line of text is.
    top, bottom = np.percentile(rows, (0.5, 99.5)) / height
    left, right = np.percentile(columns, (0.5, 99.5)) / width
    return bool(
        right - left >= MIN_TEXT_WIDTH
        and bottom - top <= MAX_TEXT_HEIGHT
        and abs((left + right) / 2 - 0.5) <= MAX_OFF_CENTRE_X
        and abs((top + bottom) / 2 - 0.5) <= MAX_OFF_CENTRE_Y
    )


def is_block_card(path: str | Path) -> bool:
    """``True`` when the picture at ``path`` is the block card; a file that cannot be read is not one."""

    import numpy as np
    from PIL import Image

    try:
        with Image.open(path) as image:
            pixels = np.asarray(image.convert("RGB"), dtype=np.float32)
    except (OSError, ValueError):
        return False
    return _is_card(pixels)


BLOCKED_CODE = "safety_filter_card"
BLOCKED_MESSAGE = (
    "Ideogram 4 failed: the model painted its 'blocked by safety filter' card instead of a picture. Nothing was saved "
    "and nothing is retried. Describe the scene in plain words, or write it as an Ideogram JSON caption."
)


def blocked_entries(job_dir: Path, entries: list[Any]) -> set[int]:
    """The positions in the model process's picture list whose file is the block card."""

    return {
        index
        for index, entry in enumerate(entries)
        if is_block_card(job_dir / Path(str(entry.get("file") or "")).name)
    }


__all__ = ["BLOCKED_CODE", "BLOCKED_MESSAGE", "blocked_entries", "is_block_card"]
