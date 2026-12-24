"""CTW-2: what can be said about a reference picture without a face score: does it open, its format, its size in pixels,
and whether the same file is there twice.

One set of rules for the PC's Character Training tab and the phone's Characters page. A check warns; it never keeps a
picture out. ``NOT_CHECKED`` names what nobody looked at, so that a tick is never read as more than it says.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image

#: The formats a character's folder keeps (``src.generation_profiles.characters``).
FORMATS = ("PNG", "JPEG", "WEBP")
_FORMAT_NAMES = {"WEBP": "WebP"}
#: Under this shorter side a face of 300 pixels, which the coach asks for, fills the whole picture or does not fit.
MIN_SIDE = 512
NOT_CHECKED = (
    "Look yourself: one person, how wide the face is and where it looks are not checked yet."
)


@dataclass(frozen=True)
class PictureFacts:
    """What was read from one file. ``problem`` says why it could not be opened, in plain words."""

    sha256: str = ""
    format: str = ""
    width: int = 0
    height: int = 0
    problem: str = ""


@dataclass(frozen=True)
class CheckLine:
    text: str
    ok: bool


@dataclass(frozen=True)
class PictureCheck:
    lines: tuple[CheckLine, ...]

    @property
    def ok(self) -> bool:
        return all(line.ok for line in self.lines)

    @property
    def problems(self) -> tuple[str, ...]:
        return tuple(line.text for line in self.lines if not line.ok)

    @property
    def summary(self) -> str:
        """One line: what is wrong, or what was found."""

        return " ".join(self.problems or [line.text for line in self.lines])


def check_pictures(facts: Sequence[PictureFacts]) -> tuple[PictureCheck, ...]:
    """The checks of ``facts``, one result each and in that order. Pure: the files were read before."""

    first: dict[str, int] = {}
    found = []
    for number, fact in enumerate(facts, start=1):
        lines = []
        if fact.problem:
            lines.append(CheckLine(fact.problem, False))
        else:
            name = _FORMAT_NAMES.get(fact.format, fact.format) or "Unknown format"
            known = fact.format in FORMATS
            lines.append(
                CheckLine(f"{name}." if known else f"{name}: use PNG, JPEG or WebP.", known)
            )
            size = f"{fact.width} × {fact.height} pixels"
            large = min(fact.width, fact.height) >= MIN_SIDE
            small = f"{size}: small. {MIN_SIDE} or more on the short side is better."
            lines.append(CheckLine(f"{size}." if large else small, large))
        if fact.sha256:
            twin = first.setdefault(fact.sha256, number)
            if twin != number:
                lines.append(CheckLine(f"The same file as picture {twin}.", False))
        found.append(PictureCheck(tuple(lines)))
    return tuple(found)


def facts_of(data: bytes) -> PictureFacts:
    """Read one picture whole, so that a file that is cut off is found too."""

    digest = hashlib.sha256(data).hexdigest()
    try:
        with Image.open(io.BytesIO(data)) as image:
            kind, (width, height) = str(image.format or ""), image.size
            try:
                image.load()
            except (OSError, ValueError, SyntaxError):
                return PictureFacts(digest, kind, width, height, "The file is damaged.")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return PictureFacts(digest, problem="This is not a picture that can be opened.")
    return PictureFacts(digest, kind, width, height)


@lru_cache(maxsize=512)
def _read(path: str, size: int, changed: int) -> PictureFacts:
    return facts_of(Path(path).read_bytes())


def read_facts(path: Path) -> PictureFacts:
    """``facts_of`` a file. It is read again only when its size or time changed."""

    try:
        stat = path.stat()
        return _read(str(path), stat.st_size, stat.st_mtime_ns)
    except FileNotFoundError:
        return PictureFacts(problem="The file is gone. Take it off and add it again.")
    except OSError:
        return PictureFacts(problem="The file could not be read.")


def check_files(paths: Iterable[Path]) -> tuple[PictureCheck, ...]:
    return check_pictures([read_facts(path) for path in paths])


__all__ = [
    "FORMATS",
    "MIN_SIDE",
    "NOT_CHECKED",
    "CheckLine",
    "PictureCheck",
    "PictureFacts",
    "check_files",
    "check_pictures",
    "facts_of",
    "read_facts",
]
