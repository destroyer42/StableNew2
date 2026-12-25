"""AI-AUTO-LOOK (SR200-7): the ``ai_looks`` section - what the PC's AI said about the pictures sent lately.

The phone shows it beside a picture and decides nothing by it. What may be said about a picture is
``LookIndex.look_for``'s answer: a hidden (held back) one is named as hidden and nothing else, one never looked at is
left out. Only closed values leave the PC: no free text, path, file name, model name or prompt.

The records file is read once a build, on the sync worker's thread, and only when it or the published list changed.
When it cannot be read the build fails, so nothing is sent and the gateway keeps what it has.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ControlContext, Section, SectionSource
from src.app.review_gateway_protocol import encode_json, utc_text
from src.review.ai_looks import NO_SUGGESTION, NOT_LOOKED, SUGGESTION, LookIndex, LookView
from src.utils import review_gateway_flags as gateway_flags

#: The gateway feature that takes the section; an older gateway is sent none.
AI_LOOKS_FEATURE = gateway_flags.AI_LOOKS
SECTION = "ai_looks"
#: As many of the newest published pictures as are asked about; the section's size then cuts it.
NEWEST_PICTURES = 2000
#: A rebuild with nothing changed (this often) hands the publisher the same section, without a read. A failed read is
#: tried again this often too.
BUILD_SECONDS = 60.0


def _entry(sha256: str, view: LookView) -> dict[str, Any]:
    entry: dict[str, Any] = {"sha256": sha256, "status": view.status}
    if view.status == NO_SUGGESTION:
        entry["reason"] = view.reason
    elif view.status == SUGGESTION:
        entry["verdict"] = view.verdict
        entry["findings"] = [
            {"category": category, "region": region} for category, region in view.findings
        ]
        if view.subject_count:
            entry["subject_count"] = view.subject_count
        looked = datetime.fromisoformat(view.looked_at)
        entry["looked_at"] = utc_text(looked if looked.tzinfo else looked.replace(tzinfo=UTC))
    return entry


def looks_section(pictures: list[tuple[str, str]], index: LookIndex, limit: int) -> Section:
    """``pictures`` as ``(sha256 sent, the PC file's sha256)``, newest first, cut to ``limit`` bytes of body."""

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    size = len(encode_json({"items": []}))
    truncated = False
    for sent, file_sha256 in pictures:
        view = index.look_for(file_sha256)
        if view.status == NOT_LOOKED or sent in seen:
            continue
        entry = _entry(sent, view)
        size += len(encode_json(entry)) + 1
        if size > limit:
            truncated = True
            break
        seen.add(sent)
        items.append(entry)
    return Section(SECTION, {"items": items}, truncated)


def section_sources(context: ControlContext, limit: int) -> tuple[SectionSource, ...]:
    #: The inputs of the last build that read, those of the last one tried, and what it built.
    built: dict[str, Any] = {"made": None, "tried": None, "sections": ()}

    def inputs(path: Path) -> tuple[Any, ...]:
        try:
            stat = path.stat()
            records: tuple[int, int] | None = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            records = None  # no file holds no look; one that cannot be read fails the build
        ledger = context.ledger
        return records, ledger.newest_sent_at("image"), ledger.published_deletions()

    def due() -> bool:
        path = context.records_path
        if path is None or context.ledger is None:
            return False
        return bool(inputs(path) != built["tried"])

    def build() -> tuple[Section, ...]:
        path = context.records_path
        if path is None or context.ledger is None:
            return ()
        now = inputs(path)  # taken before the read, so that what changes during it shows next time
        built["tried"] = now
        if now != built["made"]:
            index = LookIndex.read(path)
            pictures = context.ledger.newest_images(NEWEST_PICTURES)
            built["sections"] = (looks_section(pictures, index, limit),)
            built["made"] = now
        sections: tuple[Section, ...] = built["sections"]
        return sections

    return (SectionSource(build, build_every=BUILD_SECONDS, due=due, feature=AI_LOOKS_FEATURE),)
