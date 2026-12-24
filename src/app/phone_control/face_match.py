"""REFPACK-FACE-SCREEN: the ``face_match`` section - how alike a result's face is to its reference, for the phone to show.

Only a word and a number leave the PC, by digest or by a sitting's own ids: no embedding, reference, path or file name. A
file of a sitting that is not answered yet is left out, so the phone cannot show what it was never told.
"""

from __future__ import annotations

from typing import Any

from src.app.face_match.words import FaceMatch
from src.app.phone_control.plan import ControlContext, Section, SectionSource
from src.app.review_gateway_protocol import encode_json
from src.utils import review_gateway_flags as gateway_flags

#: The gateway feature that takes the section; an older gateway is sent none.
FACE_MATCH_FEATURE = gateway_flags.FACE_MATCH
SECTION = "face_match"
BUILD_SECONDS = 30.0


def _said(match: FaceMatch) -> dict[str, Any]:
    said: dict[str, Any] = {"status": match.status}
    if match.score is not None:
        said.update(word=match.word, score=round(match.score, 2))
    return said


def match_section(service: Any, limit: int) -> Section:
    """Newest first, the pictures and clips before the sittings, cut to ``limit`` bytes of body."""

    body: dict[str, list[dict[str, Any]]] = {"items": [], "ratings": []}
    rows = service.phone_rows()
    entries = [("items", {"sha256": sent, **_said(match)}) for sent, match in rows.items]
    entries += [
        (
            "ratings",
            {
                "task_id": rated.task_id,
                "item_id": rated.item_id,
                "clip_id": rated.clip_id,
                **_said(match),
            },
        )
        for rated, match in rows.ratings
    ]
    size = len(encode_json(body))
    seen: set[str] = set()
    for name, entry in entries:
        if name == "items" and entry["sha256"] in seen:
            continue
        size += len(encode_json(entry)) + 1
        if size > limit:
            return Section(SECTION, body, True)
        seen.add(entry.get("sha256", ""))
        body[name].append(entry)
    return Section(SECTION, body, False)


def section_sources(context: ControlContext, limit: int) -> tuple[SectionSource, ...]:
    built: dict[str, Any] = {"revision": None}

    def service() -> Any:
        return getattr(context.app, "face_match", None)

    def due() -> bool:
        found = service()
        return found is not None and found.revision != built["revision"]

    def build() -> tuple[Section, ...]:
        found = service()
        if found is None:
            return ()
        built["revision"] = found.revision
        return (match_section(found, limit),)

    return (SectionSource(build, build_every=BUILD_SECONDS, due=due, feature=FACE_MATCH_FEATURE),)
