"""REVIEW-LANES: the reason, lane, album and rating lists, and what a review decision means against them.

The defaults ship here. The owner's edits are an overlay file in the settings folder (``review_lists.json``): relabel,
reorder, hide or retire a built-in entry, change a rescue, an upload rule or the default lane, add custom entries
(ids ``c_<slug>``) and list albums. Ids are opaque and stable: a label may change, an id never does, and a built-in
entry is never removed. The PC publishes the merged lists as the ``review_lists`` catalog section.

Warn, don't block: an unknown, retired or misplaced id never refuses a decision. It is dropped and the drop is
recorded on the row.

No Tk, no queue and no evidence writes; the only I/O is the overlay file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_text
from src.utils.settings_storage import resolve_settings_dir

log = logging.getLogger(__name__)

OVERLAY_FILENAME = "review_lists.json"
LISTS_VERSION = 1

IMAGE = "image"
CLIP = "clip"
MEDIA = (IMAGE, CLIP)
KEEP = "keep"
DELETE = "delete"
HOLD = "hold"  # LANE-FREE: a lane without a Keep or a Delete
UPLOAD_NOW = "now"
UPLOAD_ON_LEAVE = "on_leave"

GALLERY_LANE = "gallery"
INBOX_LANE = "inbox"
REWORK_LANE = "rework"
CLIP_LANE = "clip"
RATE_LANE = "rate"
CONTINUE_LANE = "continue"
#: CLIP-REVIEW CR-4: make a clip again with changes. Like Rework it holds the Immich upload until the item leaves it.
AGAIN_LANE = "again"
DONE_LANE = "done"
#: DELETE-OWN-LANE: what was deleted and is still in the archive.
DELETED_LANE = "deleted"
#: A lane action that is done on the desktop, and the one that names an Immich album.
DESK_ACTION = "desk"
ALBUM_ACTION = "album"

#: Transport bounds of the published section, not quotas.
MAX_REASONS = 64
MAX_LANES = 16
MAX_ALBUMS = 50
MAX_CRITERIA = 8
MAX_LABEL = 40
MAX_ALBUM_NAME = 80
MAX_NOTE = 200
_OVERLAY_LIMIT = 256 * 1024

ENTRY_ID = re.compile(r"[a-z][a-z0-9_]{1,31}")
CUSTOM_ID = re.compile(r"c_[a-z0-9_]{1,30}")
ALBUM_ID = re.compile(r"[0-9a-f]{16}")
_LABEL = re.compile(r"[^/\\\x00-\x1f\x7f-\x9f\ud800-\udfff]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")

#: The six tags an older phone sends (``needs_fix`` is a lane, not a reason).
TAG_REASONS: Mapping[str, str] = {
    "face": "face",
    "hands": "hands",
    "anatomy": "anatomy",
    "artifact": "artifacts",
    "prompt_miss": "prompt",
}
NEEDS_FIX_TAG = "needs_fix"


@dataclass(frozen=True)
class Rescue:
    lane: str
    action: str = ""


@dataclass(frozen=True)
class Reason:
    id: str
    label: str
    verdict: str
    media: tuple[str, ...]
    order: int
    rescue: Rescue | None = None
    hidden: bool = False
    retired: bool = False


@dataclass(frozen=True)
class Lane:
    id: str
    label: str
    media: tuple[str, ...]
    actions: tuple[str, ...]
    order: int
    upload: str = UPLOAD_NOW
    system: bool = False
    hidden: bool = False
    retired: bool = False


@dataclass(frozen=True)
class Album:
    id: str
    label: str


@dataclass(frozen=True)
class Criterion:
    id: str
    label: str


@dataclass(frozen=True)
class LaneRequest:
    """The ``lane`` member of a decision, as sent (untrusted)."""

    id: str
    action: str = ""
    album_id: str = ""
    album_name: str = ""


@dataclass(frozen=True)
class DecisionChoices:
    """What a decision's reasons, note and lane mean against the lists now."""

    reasons: tuple[str, ...] = ()
    reasons_dropped: tuple[str, ...] = ()
    note: str = ""
    #: ``{id, action, album}`` of a Keep; ``None`` for a Delete.
    lane: Mapping[str, Any] | None = None
    lane_dropped: str = ""
    album_dropped: str = ""


def _image_reason(
    entry: str,
    label: str,
    order: int,
    rescue: Rescue | None = None,
    media: Sequence[str] = (IMAGE,),
) -> Reason:
    return Reason(entry, label, DELETE, tuple(media), order, rescue)


def _rework(action: str) -> Rescue:
    return Rescue(REWORK_LANE, action)


#: Delete reasons (design 5.2). Ids shared by images and clips are one entry.
_DELETE_REASONS = (
    _image_reason("face", "Face", 10, _rework("fix_face")),
    _image_reason("hands", "Hands", 20, _rework("fix_hands")),
    _image_reason("eyes", "Eyes", 30, _rework("fix_face")),
    _image_reason("bad_motion", "Bad motion", 35, media=(CLIP,)),
    _image_reason("anatomy", "Anatomy", 40, _rework(DESK_ACTION), media=MEDIA),
    _image_reason("objects", "Objects", 50, _rework(DESK_ACTION)),
    _image_reason("background", "Background", 60, _rework(DESK_ACTION)),
    _image_reason("artifacts", "Artifacts", 70, media=MEDIA),
    _image_reason("prompt", "Prompt miss", 80, media=MEDIA),
    _image_reason("composition", "Composition", 90),
    _image_reason("jitter", "Jitter", 92, media=(CLIP,)),
    _image_reason("flicker", "Flicker", 94, media=(CLIP,)),
    _image_reason("identity_drift", "Identity drift", 96, media=(CLIP,)),
    _image_reason("camera_drift", "Camera drift", 98, media=(CLIP,)),
    _image_reason("join_seam", "Seam or jump at a join", 100, media=(CLIP,)),
    _image_reason("wrong_length", "Wrong length", 102, Rescue(CONTINUE_LANE), media=(CLIP,)),
    _image_reason("frozen", "Frozen, no motion", 104, media=(CLIP,)),
    _image_reason("morphing", "Morphing", 106, media=(CLIP,)),
    _image_reason("ugly", "Just ugly", 110, media=MEDIA),
    _image_reason("duplicate", "Too similar", 120, media=MEDIA),
    _image_reason("other", "Other…", 900, media=MEDIA),
)


def _keep_reason(entry: str, label: str, order: int, media: str = IMAGE) -> Reason:
    return Reason(entry, label, KEEP, (media,), order)


_KEEP_REASONS = (
    _keep_reason("great_face", "Great face", 10),
    _keep_reason("good_hands", "Good hands", 20),
    _keep_reason("composition_good", "Composition", 30),
    _keep_reason("style_match", "Style match", 40),
    _keep_reason("lighting", "Lighting", 50),
    _keep_reason("pose", "Pose", 60),
    _keep_reason("smooth_motion", "Smooth motion", 70, CLIP),
    _keep_reason("identity_kept", "Stays the same person", 80, CLIP),
    _keep_reason("good_camera", "Good camera", 90, CLIP),
)

#: Lanes (design 5.2). Rework holds its Immich upload until the item leaves it (owner decision D2); so does Again
#: (CLIP-REVIEW OD-C4), because a clip kept for making again is usually one the owner does not want to keep.
_LANES = (
    Lane(
        REWORK_LANE,
        "Rework",
        (IMAGE,),
        ("fix_face", "fix_hands", "fix_both", "another_model", "aspect_ratio", DESK_ACTION),
        10,
        upload=UPLOAD_ON_LEAVE,
    ),
    Lane(CONTINUE_LANE, "Continue", (CLIP,), ("continue_clip",), 12),
    Lane(AGAIN_LANE, "Again", (CLIP,), ("rerun_clip",), 13, upload=UPLOAD_ON_LEAVE),
    Lane("storyboard", "Storyboard", (CLIP,), (DESK_ACTION,), 14),
    Lane("harvest", "Harvest motion", (CLIP,), (DESK_ACTION,), 16),
    Lane(CLIP_LANE, "Make clip", (IMAGE,), ("make_video",), 20),
    Lane(RATE_LANE, "Rate", MEDIA, ("rate_sitting",), 30),
    Lane(GALLERY_LANE, "Gallery", MEDIA, (ALBUM_ACTION,), 40),
    Lane(INBOX_LANE, "Later", MEDIA, (), 50),
    # DELETE-OWN-LANE: built by the PC from what is deleted now, so nothing is ever moved into it.
    Lane(DELETED_LANE, "Deleted", MEDIA, (), 998, system=True),
    Lane(DONE_LANE, "Finished", MEDIA, (), 999, system=True),
)

_RATE_CRITERIA = (
    Criterion("overall", "Overall"),
    Criterion("face", "Face"),
    Criterion("hands", "Hands"),
    Criterion("composition", "Composition"),
    Criterion("prompt_match", "Prompt match"),
)

#: Owner decision D1: a Keep with no chip goes to the Gallery lane.
_DEFAULT_LANE: Mapping[str, str] = {IMAGE: GALLERY_LANE, CLIP: GALLERY_LANE}


def album_id(name: str) -> str:
    """The first 16 hex of the SHA-256 of the name (the RG-140 model id rule)."""

    return hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def _reason_body(entry: Reason) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": entry.id,
        "label": entry.label,
        "verdict": entry.verdict,
        "media": list(entry.media),
        "order": entry.order,
    }
    if entry.rescue is not None:
        body["rescue"] = {"lane": entry.rescue.lane}
        if entry.rescue.action:
            body["rescue"]["action"] = entry.rescue.action
    body.update({name: True for name in ("hidden", "retired") if getattr(entry, name)})
    return body


def _lane_body(entry: Lane) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": entry.id,
        "label": entry.label,
        "media": list(entry.media),
        "actions": list(entry.actions),
        "upload": entry.upload,
        "order": entry.order,
    }
    body.update({name: True for name in ("system", "hidden", "retired") if getattr(entry, name)})
    return body


def _bounded(entries: Sequence[Any], limit: int) -> list[Any]:
    """Within the section bound: retired entries go first, then the last in order."""

    ordered = sorted(entries, key=lambda entry: (entry.retired, entry.order, entry.id))
    return sorted(ordered[:limit], key=lambda entry: (entry.order, entry.id))


@dataclass(frozen=True)
class ReviewLists:
    reasons: tuple[Reason, ...]
    lanes: tuple[Lane, ...]
    default_lane: Mapping[str, str]
    albums: tuple[Album, ...] = ()
    rate_criteria: tuple[Criterion, ...] = _RATE_CRITERIA

    def reason(self, entry: str) -> Reason | None:
        return next((found for found in self.reasons if found.id == entry), None)

    def lane(self, entry: str) -> Lane | None:
        return next((found for found in self.lanes if found.id == entry), None)

    def _offered(self, entry: str, media: str) -> Lane | None:
        """The lane, when it can take this media. A hidden lane still takes what a phone with older lists sends."""

        found = self.lane(entry)
        if entry == DELETED_LANE:  # only a Delete puts an item there
            return None
        return found if found and not found.retired and media in found.media else None

    def default_lane_for(self, media: str) -> str:
        entry = self.default_lane.get(media, GALLERY_LANE)
        return entry if entry != DONE_LANE and self._offered(entry, media) else GALLERY_LANE

    def body(self) -> tuple[dict[str, Any], bool]:
        """The ``review_lists`` section body, and whether the bounds left anything out."""

        reasons = _bounded(self.reasons, MAX_REASONS)
        lanes = _bounded(self.lanes, MAX_LANES)
        body = {
            "version": LISTS_VERSION,
            "reasons": [_reason_body(entry) for entry in reasons],
            "lanes": [_lane_body(entry) for entry in lanes],
            "default_lane": {media: self.default_lane_for(media) for media in MEDIA},
            "albums": [{"id": a.id, "label": a.label} for a in self.albums[:MAX_ALBUMS]],
            "rate_criteria": [
                {"id": c.id, "label": c.label} for c in self.rate_criteria[:MAX_CRITERIA]
            ],
        }
        truncated = len(reasons) < len(self.reasons) or len(lanes) < len(self.lanes)
        return body, truncated or len(self.albums) > MAX_ALBUMS

    def choose(
        self,
        *,
        verdict: str,
        media: str,
        reasons: Sequence[str] = (),
        note: str = "",
        lane: LaneRequest | None = None,
        tags: Collection[str] = (),
    ) -> DecisionChoices:
        """What a decision's members mean (design 4.2). Never refuses."""

        asked = list(reasons)
        if not asked and lane is None and tags:  # an older phone
            asked = [TAG_REASONS[tag] for tag in tags if tag in TAG_REASONS]
            if NEEDS_FIX_TAG in tags and verdict == KEEP:
                lane = LaneRequest(REWORK_LANE)
        kept: list[str] = []
        dropped: list[str] = []
        for entry in dict.fromkeys(asked):
            found = self.reason(entry)
            # A Delete reason on a Keep stays: it is what the item was rescued from, or an older phone's tag.
            fits = (
                found is not None
                and not found.retired
                and media in found.media
                and not (found.verdict == KEEP and verdict == DELETE)
            )
            (kept if fits else dropped).append(entry)
        choices = DecisionChoices(tuple(kept), tuple(dropped), clean_note(note))
        if verdict not in (KEEP, HOLD):
            return choices
        return self._with_lane(choices, media, lane)

    def _with_lane(
        self, choices: DecisionChoices, media: str, asked: LaneRequest | None
    ) -> DecisionChoices:
        entry = self._offered(asked.id, media) if asked is not None else None
        found: dict[str, Any] = {
            "id": entry.id if entry else self.default_lane_for(media),
            "action": None,
            "album": None,
        }
        if entry is None or asked is None:
            return replace(choices, lane=found, lane_dropped=asked.id if asked else "")
        found["action"] = asked.action if asked.action in entry.actions else None
        album, dropped = None, ""
        if asked.album_id:
            listed = next((a for a in self.albums if a.id == asked.album_id), None)
            if listed is not None and ALBUM_ACTION in entry.actions:
                album = {"id": listed.id, "name": listed.label}
            else:
                dropped = asked.album_id
        elif asked.album_name:
            name = asked.album_name.strip()
            if _album_name(name) and ALBUM_ACTION in entry.actions:
                album = {"name": name}
            else:
                dropped = name[:MAX_ALBUM_NAME]
        found["album"] = album
        return replace(choices, lane=found, album_dropped=dropped)


def clean_note(note: str) -> str:
    """Plain text: control characters out, whitespace collapsed, at most 200 characters."""

    return " ".join(_CONTROL.sub(" ", str(note or "")).split())[:MAX_NOTE].strip()


def default_lists() -> ReviewLists:
    return ReviewLists((*_DELETE_REASONS, *_KEEP_REASONS), _LANES, dict(_DEFAULT_LANE))


# -- the owner's overlay -------------------------------------------------------------------------------------------


def default_overlay_path() -> Path:
    return resolve_settings_dir() / OVERLAY_FILENAME


def read_overlay(path: Path) -> dict[str, Any]:
    """The stored overlay; ``{}`` when there is none or it cannot be used (the defaults then apply)."""

    try:
        with open(path, "rb") as stream:
            raw = stream.read(_OVERLAY_LIMIT + 1)
        if len(raw) > _OVERLAY_LIMIT:
            raise ValueError("too large")
        value = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as error:
        log.warning("The review lists overlay was not read (%s)", type(error).__name__)
        return {}
    return value


def write_overlay(path: Path, overlay: Mapping[str, Any]) -> None:
    """Save atomically. Raises ``OSError`` when it cannot be written."""

    text = json.dumps({"version": LISTS_VERSION, **overlay}, indent=2, ensure_ascii=False)
    atomic_write_text(path, text + "\n")


def load_review_lists(path: Path | None = None) -> ReviewLists:
    """The defaults with the owner's overlay applied. A wrong overlay member is skipped, never raised."""

    return apply_overlay(default_lists(), read_overlay(path or default_overlay_path()))


def apply_overlay(base: ReviewLists, overlay: Mapping[str, Any]) -> ReviewLists:
    lanes = _overlaid(base.lanes, overlay.get("lanes"), _changed_lane, _custom_lane)
    reasons = _overlaid(base.reasons, overlay.get("reasons"), _changed_reason, _custom_reason)
    default_lane = dict(base.default_lane)
    chosen = _mapping(overlay.get("default_lane"))
    default_lane.update(
        {
            media: str(chosen[media])
            for media in MEDIA
            if isinstance(chosen.get(media), str) and ENTRY_ID.fullmatch(chosen[media])
        }
    )
    names = overlay.get("albums")
    albums: dict[str, Album] = {}
    for name in names if isinstance(names, list) else []:
        if isinstance(name, str) and _album_name(name.strip()):
            albums.setdefault(album_id(name.strip()), Album(album_id(name.strip()), name.strip()))
    return ReviewLists(
        tuple(reasons),
        tuple(lanes),
        default_lane,
        tuple(albums.values())[:MAX_ALBUMS],
        base.rate_criteria,
    )


def new_custom_id(label: str, taken: Collection[str]) -> str:
    """``c_<slug>``, not one already used. Retired entries stay in the overlay, so an id is never reused."""

    slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")[:24] or "entry"
    found, number = f"c_{slug}", 2
    while found in taken:
        found, number = f"c_{slug}_{number}", number + 1
    return found


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _album_name(name: str) -> bool:
    return len(name) <= MAX_ALBUM_NAME and bool(_LABEL.fullmatch(name))


def _label(value: Any) -> str:
    text = value.strip() if isinstance(value, str) else ""
    return text if len(text) <= MAX_LABEL and _LABEL.fullmatch(text) else ""


def _ids(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(dict.fromkeys(v for v in value if isinstance(v, str) and ENTRY_ID.fullmatch(v)))[
        :16
    ]


def _media(value: Any) -> tuple[str, ...]:
    return tuple(media for media in MEDIA if isinstance(value, list) and media in value)


def _common(entry: Any, change: Mapping[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    if label := _label(change.get("label")):
        found["label"] = label
    if type(change.get("order")) is int and 0 <= change["order"] <= 100_000:
        found["order"] = change["order"]
    for name in ("hidden", "retired"):
        if type(change.get(name)) is bool:
            found[name] = change[name]
    return found


def _rescue(value: Any) -> Rescue | None:
    lane = _mapping(value).get("lane")
    if not isinstance(lane, str) or not ENTRY_ID.fullmatch(lane):
        return None
    action = _mapping(value).get("action")
    valid = isinstance(action, str) and ENTRY_ID.fullmatch(action)
    return Rescue(lane, str(action) if valid else "")


def _changed_reason(entry: Reason, change: Mapping[str, Any]) -> Reason:
    found = _common(entry, change)
    if "rescue" in change and entry.verdict == DELETE:
        found["rescue"] = _rescue(change["rescue"])  # ``null`` removes it
    return replace(entry, **found)


def _custom_reason(entry: str, change: Mapping[str, Any]) -> Reason | None:
    label, media = _label(change.get("label")), _media(change.get("media"))
    verdict = change.get("verdict")
    if not label or not media or verdict not in (KEEP, DELETE):
        return None
    return _changed_reason(Reason(entry, label, str(verdict), media, 500), change)


def _changed_lane(entry: Lane, change: Mapping[str, Any]) -> Lane:
    if entry.system:
        return entry
    found = _common(entry, change)
    if change.get("upload") in (UPLOAD_NOW, UPLOAD_ON_LEAVE):
        found["upload"] = change["upload"]
    return replace(entry, **found)


def _custom_lane(entry: str, change: Mapping[str, Any]) -> Lane | None:
    label, media = _label(change.get("label")), _media(change.get("media"))
    if not label or not media:
        return None
    return _changed_lane(Lane(entry, label, media, _ids(change.get("actions")), 500), change)


def _overlaid(base: Sequence[Any], changes: Any, change: Any, custom: Any) -> list[Any]:
    found = _mapping(changes)
    built_in = {entry.id for entry in base}
    merged = [
        change(entry, _mapping(found.get(entry.id))) if entry.id in found else entry
        for entry in base
    ]
    for entry, value in found.items():
        if entry not in built_in and isinstance(entry, str) and CUSTOM_ID.fullmatch(entry):
            added = custom(entry, _mapping(value))
            if added is not None:
                merged.append(added)
    return merged


__all__ = [
    "AGAIN_LANE",
    "ALBUM_ACTION",
    "ALBUM_ID",
    "CLIP",
    "CLIP_LANE",
    "CONTINUE_LANE",
    "DELETE",
    "DESK_ACTION",
    "DONE_LANE",
    "ENTRY_ID",
    "GALLERY_LANE",
    "IMAGE",
    "KEEP",
    "MAX_ALBUM_NAME",
    "MAX_NOTE",
    "NEEDS_FIX_TAG",
    "RATE_LANE",
    "REWORK_LANE",
    "TAG_REASONS",
    "Album",
    "Criterion",
    "DecisionChoices",
    "Lane",
    "LaneRequest",
    "Reason",
    "Rescue",
    "ReviewLists",
    "album_id",
    "apply_overlay",
    "clean_note",
    "default_lists",
    "default_overlay_path",
    "load_review_lists",
    "new_custom_id",
    "read_overlay",
    "write_overlay",
]
