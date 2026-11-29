"""REVIEW-LANES 5.3: the owner's edits to the review reasons, lanes and albums, as a draft of the overlay.

The defaults ship in code (``review_lists``); the owner's edits are an overlay saved atomically to
``review_lists.json`` in the app settings folder. A built-in entry can be relabelled, reordered, hidden or retired but
never deleted; a custom entry gets a ``c_<slug>`` id once, and once saved it is retired rather than removed, so an
id is never reused. Every change is checked by applying the overlay: what the PC would not accept is refused here.

Pure apart from ``load`` and ``save``; no Tk.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.review.review_lists import (
    CLIP,
    DELETE,
    DONE_LANE,
    IMAGE,
    KEEP,
    MAX_ALBUM_NAME,
    Lane,
    Reason,
    ReviewLists,
    apply_overlay,
    default_lists,
    new_custom_id,
    read_overlay,
    write_overlay,
)

#: The three lists of the editor (design 5.3).
DELETE_REASONS = "delete"
KEEP_REASONS = "keep"
LANES = "lanes"
KINDS = (DELETE_REASONS, KEEP_REASONS, LANES)
_LABEL_RULE = "A label is 1 to 40 characters, without / or \\ or control characters."


class EditRefused(ValueError):
    """A change the lists cannot take; the message says why, in the owner's words."""


@dataclass(frozen=True)
class EntryRow:
    """One line of an editor list."""

    id: str
    label: str
    image: bool
    clip: bool
    built_in: bool
    hidden: bool
    retired: bool
    system: bool = False
    rescue: str = ""

    @property
    def state(self) -> str:
        if self.retired:
            return "Retired"
        if self.hidden:
            return "Hidden"
        return "System" if self.system else "Shown"


def _section(kind: str) -> str:
    return LANES if kind == LANES else "reasons"


class ListsDraft:
    """The overlay being edited. ``dirty`` is whether it differs from what was loaded or last saved."""

    def __init__(self, overlay: Mapping[str, Any] | None = None) -> None:
        base = default_lists()
        self._built_in = {
            "reasons": {entry.id for entry in base.reasons},
            LANES: {entry.id for entry in base.lanes},
        }
        found = copy.deepcopy(dict(overlay or {}))
        found.pop("version", None)
        for section in ("reasons", LANES, "default_lane"):
            if not isinstance(found.get(section), dict):
                found[section] = {}
        if not isinstance(found.get("albums"), list):
            found["albums"] = []
        self._overlay: dict[str, Any] = found
        self._saved = self._custom_ids()
        self.dirty = False

    @classmethod
    def load(cls, path: Path) -> ListsDraft:
        return cls(read_overlay(path))

    def save(self, path: Path) -> None:
        """Write the overlay atomically (``OSError`` when it could not be written)."""

        write_overlay(path, self.overlay())
        self._saved = self._custom_ids()
        self.dirty = False

    def overlay(self) -> dict[str, Any]:
        return copy.deepcopy(self._overlay)

    def lists(self) -> ReviewLists:
        return apply_overlay(default_lists(), self._overlay)

    # -- reading ---------------------------------------------------------------------------------------------------

    def _custom_ids(self) -> set[str]:
        return {
            entry
            for section in ("reasons", LANES)
            for entry in self._overlay[section]
            if entry not in self._built_in[section]
        }

    def _entries(self, kind: str, lists: ReviewLists | None = None) -> list[Any]:
        found = lists or self.lists()
        if kind == LANES:
            entries: list[Any] = list(found.lanes)
        else:
            verdict = DELETE if kind == DELETE_REASONS else KEEP
            entries = [reason for reason in found.reasons if reason.verdict == verdict]
        return sorted(entries, key=lambda entry: (entry.order, entry.id))

    def _entry(self, kind: str, entry_id: str) -> Any:
        found = next((entry for entry in self._entries(kind) if entry.id == entry_id), None)
        if found is None:
            raise EditRefused("That entry is not in this list.")
        return found

    def rows(self, kind: str) -> list[EntryRow]:
        section = _section(kind)
        return [
            EntryRow(
                entry.id,
                entry.label,
                IMAGE in entry.media,
                CLIP in entry.media,
                entry.id in self._built_in[section],
                entry.hidden,
                entry.retired,
                bool(getattr(entry, "system", False)),
                self._rescue_text(entry),
            )
            for entry in self._entries(kind)
        ]

    def _rescue_text(self, entry: Any) -> str:
        rescue = getattr(entry, "rescue", None)
        if rescue is None:
            return ""
        lane = self.lists().lane(rescue.lane)
        label = lane.label if lane is not None else rescue.lane
        return f"{label} → {rescue.action}" if rescue.action else label

    def is_built_in(self, kind: str, entry_id: str) -> bool:
        return entry_id in self._built_in[_section(kind)]

    def default_lane(self, media: str) -> str:
        return self.lists().default_lane_for(media)

    def albums(self) -> list[str]:
        return [album.label for album in self.lists().albums]

    # -- changing --------------------------------------------------------------------------------------------------

    def _change(self, kind: str, entry_id: str, values: Mapping[str, Any]) -> None:
        changes = self._overlay[_section(kind)]
        before = copy.deepcopy(changes.get(entry_id))
        changes.setdefault(entry_id, {}).update(values)
        self._check_or_revert(kind, entry_id, before)
        self.dirty = True

    def _check_or_revert(self, kind: str, entry_id: str, before: Any) -> None:
        """Keep a change only when the PC would apply it (``apply_overlay`` skips what it cannot use)."""

        changes = self._overlay[_section(kind)]
        wanted = changes[entry_id]
        entry = next((found for found in self._entries(kind) if found.id == entry_id), None)
        accepted = entry is not None and all(
            _applied(entry, name, value) for name, value in wanted.items()
        )
        if accepted:
            return
        if before is None:
            del changes[entry_id]
        else:
            changes[entry_id] = before
        raise EditRefused(
            _LABEL_RULE if "label" in wanted else "The lists cannot take that change."
        )

    def add(self, kind: str, label: str, media: Sequence[str]) -> str:
        """A custom entry; returns its new id."""

        chosen = [item for item in (IMAGE, CLIP) if item in media]
        if not chosen:
            raise EditRefused("Choose Image, Clip or both.")
        taken = (
            set(self._built_in["reasons"]) | set(self._built_in[LANES]) | self._all_overlay_ids()
        )
        entry_id = new_custom_id(label, taken)
        orders = [
            entry.order for entry in self._entries(kind) if not getattr(entry, "system", False)
        ]
        values: dict[str, Any] = {
            "label": label.strip(),
            "media": chosen,
            "order": min(100_000, max(orders, default=0) + 10),
        }
        if kind != LANES:
            values["verdict"] = DELETE if kind == DELETE_REASONS else KEEP
        self._change(kind, entry_id, values)
        return entry_id

    def _all_overlay_ids(self) -> set[str]:
        return set(self._overlay["reasons"]) | set(self._overlay[LANES])

    def rename(self, kind: str, entry_id: str, label: str) -> None:
        self._editable(kind, entry_id)
        self._change(kind, entry_id, {"label": label.strip()})

    def set_hidden(self, kind: str, entry_id: str, hidden: bool) -> None:
        self._editable(kind, entry_id)
        self._change(kind, entry_id, {"hidden": bool(hidden)})

    def set_retired(self, kind: str, entry_id: str, retired: bool) -> None:
        self._editable(kind, entry_id)
        self._change(kind, entry_id, {"retired": bool(retired)})

    def _editable(self, kind: str, entry_id: str) -> Any:
        entry = self._entry(kind, entry_id)
        if getattr(entry, "system", False):
            raise EditRefused(f"{entry.label} is the system lane and cannot be changed.")
        return entry

    def move(self, kind: str, entry_id: str, step: int) -> None:
        """Move one place up (``-1``) or down (``+1``); the list is renumbered 10, 20, 30 …"""

        self._editable(kind, entry_id)
        entries = [entry for entry in self._entries(kind) if not getattr(entry, "system", False)]
        ids = [entry.id for entry in entries]
        index = ids.index(entry_id)
        target = index + (1 if step > 0 else -1)
        if not 0 <= target < len(ids):
            return
        ids[index], ids[target] = ids[target], ids[index]
        changes = self._overlay[_section(kind)]
        for number, moved in enumerate(ids, start=1):
            changes.setdefault(moved, {})["order"] = number * 10
        self.dirty = True

    def delete(self, kind: str, entry_id: str) -> str:
        """``removed`` (a custom entry never saved), ``retired`` (a saved custom entry); a built-in is refused."""

        entry = self._editable(kind, entry_id)
        if self.is_built_in(kind, entry_id):
            raise EditRefused(
                f"{entry.label} is built in, so it cannot be deleted. Hide it or retire it instead."
            )
        if entry_id in self._saved:
            self.set_retired(kind, entry_id, True)
            return "retired"
        del self._overlay[_section(kind)][entry_id]
        self.dirty = True
        return "removed"

    def set_rescue(self, entry_id: str, lane_id: str, action: str = "") -> None:
        """The rescue of a custom Delete reason (``lane_id`` ``""`` removes it)."""

        entry: Reason = self._entry(DELETE_REASONS, entry_id)
        if self.is_built_in(DELETE_REASONS, entry_id):
            raise EditRefused("A built-in reason keeps its own rescue.")
        if not lane_id:
            self._change(DELETE_REASONS, entry_id, {"rescue": None})
            return
        lane = self.lists().lane(lane_id)
        if lane is None or lane.retired or lane.system or not set(entry.media) & set(lane.media):
            raise EditRefused("Choose a lane that takes the same media as the reason.")
        if action and action not in lane.actions:
            raise EditRefused(f"{lane.label} does not offer that action.")
        rescue = {"lane": lane_id, **({"action": action} if action else {})}
        self._change(DELETE_REASONS, entry_id, {"rescue": rescue})

    def set_default_lane(self, media: str, lane_id: str) -> None:
        lane: Lane | None = self.lists().lane(lane_id)
        if lane is None or lane.retired or lane.id == DONE_LANE or media not in lane.media:
            raise EditRefused("The default lane must be a lane that takes that media.")
        self._overlay["default_lane"][media] = lane_id
        self.dirty = True

    def add_album(self, name: str) -> None:
        text = name.strip()
        if text in self.albums():
            raise EditRefused("That album is already in the list.")
        self._overlay["albums"].append(text)
        if text not in self.albums():
            self._overlay["albums"].pop()
            raise EditRefused(
                f"An album name is 1 to {MAX_ALBUM_NAME} characters, without / or \\, and the list holds 50."
            )
        self.dirty = True

    def remove_album(self, name: str) -> None:
        """Off the list the phone picks from; decisions that named it keep it, and Immich keeps the album."""

        albums = self._overlay["albums"]
        kept = [album for album in albums if not (isinstance(album, str) and album.strip() == name)]
        if len(kept) != len(albums):
            self._overlay["albums"] = kept
            self.dirty = True


def _applied(entry: Any, name: str, value: Any) -> bool:
    if name == "rescue":
        rescue = getattr(entry, "rescue", None)
        if value is None:
            return rescue is None
        return (
            rescue is not None
            and rescue.lane == value.get("lane")
            and rescue.action == value.get("action", "")
        )
    if name == "media":
        return list(entry.media) == list(value)
    return bool(getattr(entry, name, None) == value)


__all__ = [
    "DELETE_REASONS",
    "KEEP_REASONS",
    "KINDS",
    "LANES",
    "EditRefused",
    "EntryRow",
    "ListsDraft",
]
