"""PC-RATINGS-LEFT: the ``clip_rated`` section - the current rating of each clip the phone has.

A clip can be rated on the phone (with its Keep or Delete) and on the PC (Review, Rate clip...). The phone keeps its own
last answer; this says what stands on the PC and since when, so that its chips show the later of the two. A clip whose
rating was taken away is listed with no answers. Only closed values leave the PC.

The records file is read once a build, on the sync worker's thread, and only when it or the published list changed.
When it cannot be read the build fails, so nothing is sent and the gateway keeps what it has.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ControlContext, Section, SectionSource
from src.app.review_gateway_protocol import encode_json, utc_text
from src.review.clip_review import (
    ACTION_OUTCOME_OF,
    SavedClipRating,
    moment,
    read_clip_reviews,
)
from src.utils import review_gateway_flags as gateway_flags

#: The gateway feature that takes the section; an older gateway is sent none.
CLIP_RATED_FEATURE = gateway_flags.CLIP_RATED
SECTION = "clip_rated"
#: As many of the clips rated last as are looked up; the section's size then cuts them.
NEWEST_RATED = 1000
#: A rebuild with nothing changed hands the publisher the same section, without a read. A failed read is tried again
#: this often too.
BUILD_SECONDS = 60.0

_ANSWER_OF = {stored: answer for answer, stored in ACTION_OUTCOME_OF.items()}
_LONG_AGO = datetime.min.replace(tzinfo=UTC)


def _rated_at(rating: SavedClipRating) -> datetime:
    return moment(rating.rated_at) or _LONG_AGO


def current_by_clip(records_path: Path) -> list[SavedClipRating]:
    """The rating that stands for each clip's bytes, the one given last first."""

    latest: dict[str, SavedClipRating] = {}
    for rating in read_clip_reviews(records_path).values():
        held = latest.get(rating.artifact_sha256)
        if held is None or rating.revision >= held.revision:
            latest[rating.artifact_sha256] = rating
    return sorted(latest.values(), key=_rated_at, reverse=True)


def rated_section(
    ratings: list[SavedClipRating], sent_as: Callable[[str], str | None], limit: int
) -> Section:
    """``sent_as`` gives the digest the phone knows a file of this PC by, or ``None`` when it does not have it."""

    items: list[dict[str, Any]] = []
    size = len(encode_json({"items": []}))
    truncated = len(ratings) > NEWEST_RATED
    for rating in ratings[:NEWEST_RATED]:
        sent = sent_as(rating.artifact_sha256)
        if sent is None:
            continue
        entry = {
            "sha256": sent,
            "ratings": {
                name: _ANSWER_OF[value] if name == "action" else value
                for name, value in rating.categories.items()
            },
            "rated_at": utc_text(_rated_at(rating)),
        }
        size += len(encode_json(entry)) + 1
        if size > limit:
            truncated = True
            break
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
            records = None  # no file holds no rating; one that cannot be read fails the build
        ledger = context.ledger
        return records, ledger.newest_sent_at("video"), ledger.published_deletions()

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
            ledger = context.ledger

            def sent_as(digest: str) -> str | None:
                row = ledger.published_by_file(digest)
                return str(row["sha256"]) if row is not None else None

            built["sections"] = (rated_section(current_by_clip(path), sent_as, limit),)
            built["made"] = now
        sections: tuple[Section, ...] = built["sections"]
        return sections

    return (SectionSource(build, build_every=BUILD_SECONDS, due=due, feature=CLIP_RATED_FEATURE),)
