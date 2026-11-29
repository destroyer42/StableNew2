"""DATA-HOLES: a job is not queued when a source image it names cannot be read.

Each distinct source image of a submission is opened once (the header only: format and size, no pixel decode). A file
that is missing, cannot be opened or is not a picture is a real block (AGENTS.md section 2: missing or unreadable
inputs), reported when the batch is submitted instead of by one failed job for every job made from it. Inputs that are
not still images (the clips of a movie assembly) are not looked at. Only the header is checked, so a picture cut short
after its header still fails when it runs.
"""

from __future__ import annotations

import warnings
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PIL import Image

_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"})
_LISTED = 5


class UnreadableSourceError(ValueError):
    """A submission names a source image that cannot be read; nothing was queued."""

    def __init__(self, problems: dict[str, str]) -> None:
        self.problems = dict(problems)
        shown = [f"{path}: {reason}" for path, reason in list(self.problems.items())[:_LISTED]]
        if len(self.problems) > _LISTED:
            shown.append(f"and {len(self.problems) - _LISTED} more")
        super().__init__("Nothing was queued. Unreadable source image: " + "; ".join(shown))


def unreadable_reason(path: str | Path) -> str:
    """Why the picture at ``path`` cannot be read, or ``""``."""

    source = Path(path)
    if not source.is_file():
        return "the file does not exist"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(source) as image:
                width, height = image.size
    except Image.UnidentifiedImageError:
        return "it is not a picture this app can read"
    except Image.DecompressionBombError:
        return "it is too large to open"
    except (OSError, ValueError, SyntaxError) as error:
        return f"it cannot be opened ({type(error).__name__})"
    return "" if width > 0 and height > 0 else "it has no size"


def require_readable_sources(records: Iterable[Any]) -> tuple[Any, ...]:
    """``records`` as a tuple; ``UnreadableSourceError`` names every unreadable source image among them."""

    batch = tuple(records)
    checked: dict[str, str] = {}
    for record in batch:
        for value in getattr(record, "input_image_paths", None) or ():
            path = str(value or "")
            if path in checked or Path(path).suffix.lower() not in _IMAGE_SUFFIXES:
                continue
            checked[path] = unreadable_reason(path)
    if problems := {path: reason for path, reason in checked.items() if reason}:
        raise UnreadableSourceError(problems)
    return batch


__all__ = ["UnreadableSourceError", "require_readable_sources", "unreadable_reason"]
