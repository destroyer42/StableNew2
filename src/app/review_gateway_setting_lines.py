"""UXM-05: the "what will run, and why" lines of a check, as the phone's summary carries them.

An acknowledgement takes 64 KB, settings form included, so the lines are bounded here. They are words for the reader:
they are not part of the summary's revision, and an admitted receipt has none.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from typing import Any, Final

from src.app.review_gateway_protocol import ActionSummary, encode_json, scrub_text
from src.pipeline.setting_source_lines import PHONE_PAGE, SourceLines, source_lines

MAX_SOURCES_SHORT: Final = 12
MAX_SOURCES_FULL: Final = 60
MAX_SOURCES_LINE: Final = 300
MAX_SOURCES_BYTES: Final = 8 * 1024
#: Room for the closing line of a list and for the names of the two lists.
_SPARE: Final = 200


def pack_sources(app: Any, maps: Sequence[Mapping[str, Any] | None]) -> SourceLines:
    """What will run and why, as the PC's Preview words it. LoRA names stay hidden in hidden-content mode."""

    mode = getattr(getattr(app, "app_state", None), "content_visibility_mode", None)
    return source_lines(maps, visible=str(mode or "nsfw") != "sfw", page=PHONE_PAGE)


def _text(line: str) -> str:
    whole = scrub_text(line, 4000)
    if len(whole) <= MAX_SOURCES_LINE:
        return whole
    return whole[: MAX_SOURCES_LINE - 2].rsplit(" ", 1)[0].rstrip(" ,:") + " …"


def _fitted(lines: tuple[str, ...], most: int, room: int) -> list[str]:
    kept = [_text(line) for line in lines]
    dropped = 0
    while kept and (len(kept) + bool(dropped) > most or len(encode_json({"": kept})) > room):
        kept.pop()
        dropped += 1
    if dropped:
        what = "setting is" if dropped == 1 else "settings are"
        kept.append(f"{dropped} more {what} not listed here.")
    return kept


def sources_payload(lines: SourceLines) -> dict[str, list[str]]:
    """The lines within ``MAX_SOURCES_BYTES``. What does not fit is counted in a last line; no line is cut inside a word."""

    short = _fitted(lines.short, MAX_SOURCES_SHORT, MAX_SOURCES_BYTES // 2 - _SPARE)
    left = MAX_SOURCES_BYTES - len(encode_json({"": short})) - _SPARE
    return {"short": short, "full": _fitted(lines.full, MAX_SOURCES_FULL, left)}


@dataclass(frozen=True)
class CheckedSummary(ActionSummary):
    """The summary of a check, before queueing: it also says what decided each setting."""

    sources: SourceLines | None = None

    def payload(self) -> dict[str, Any]:
        body = super().payload()
        if self.sources is not None and (self.sources.short or self.sources.full):
            body["settings_sources"] = sources_payload(self.sources)
        return body


def checked_summary(summary: ActionSummary, sources: SourceLines | None) -> ActionSummary:
    """``summary`` with the lines of its compile; the revision stays as it is."""

    same = {field.name: getattr(summary, field.name) for field in fields(ActionSummary)}
    return CheckedSummary(**same, sources=sources)


__all__ = ["CheckedSummary", "checked_summary", "pack_sources", "sources_payload"]
