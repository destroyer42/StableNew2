"""PHONE-CONTROL P4: compiled clips as one ``CompiledAction``: the summary, each clip's record of what was set,
and, for variants, the one named batch that makes them a group on the phone.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from src.app.phone_control.clip_sets import LABELS, SETTINGS_VERSION
from src.app.phone_control.plan import ActionRefused, CompiledAction
from src.pipeline.phone_settings_provenance import (
    PHONE_SETTINGS_CHANGES_KEY,
    PHONE_SETTINGS_KEY,
    PHONE_SETTINGS_VERSION_KEY,
)
from src.pipeline.policy_warnings import PolicyWarning, with_provenance_metadata
from src.video.licence_attestation import (
    attestation_record,
    declared_attestation,
    with_attestation,
)

#: The phone's compare view knows a variant group by this name (``features/clips``).
GROUP_NAME: Final = "Clip variants"
_BATCH_SCHEMA: Final = "stablenew.batch.v1"
_BATCH_KIND: Final = "video_workflow"
_SHOWN: Final = 160


def short(text: Any) -> str:
    words = " ".join(str(text).split())
    return words if len(words) <= _SHOWN else words[: _SHOWN - 1] + "…"


def _line(change: Mapping[str, str]) -> str:
    if not change["from"]:
        return f"{change['label']}: + {change['to']}"
    return f"{change['label']} {change['from']} → {change['to']}"


@dataclass(frozen=True)
class Clip:
    """One compiled clip and what the summary and the phone say about it."""

    record: Any
    require_current: Callable[[], None]
    #: Everything that decides what runs, without ids or a seed the PC drew.
    identity: tuple[str, ...]
    #: ``{key: value}`` the phone set, and how each reads.
    values: Mapping[str, Any]
    shown: Mapping[str, str]
    #: key -> ``(from, note)`` for the summary's change list.
    was: Mapping[str, tuple[str, str]]
    warnings: tuple[PolicyWarning, ...]
    attestation_text: str
    headline: str
    #: PB-2: what the clip runs and for how long, for a summary of many (empty for a clip not made by ``make_clip``).
    workflow_id: str = ""
    frames: int = 0
    seconds: float = 0.0


def _change(clip: Clip, key: str) -> dict[str, str]:
    was, note = clip.was.get(key, ("", ""))
    change = {"key": key, "label": LABELS[key], "from": was, "to": clip.shown[key]}
    return {**change, "note": note} if note else change


def _varied(clip: Clip, vary: str) -> str:
    """How this clip's own value reads; an empty one asks for nothing."""

    return clip.shown.get(vary, "as before")


def _varies(label: str, texts: Sequence[str]) -> tuple[str, ...]:
    """``Varies: …`` in as few summary lines as hold every clip's value uncut (helper names are long)."""

    lines = [f"Varies: {label} {texts[0]}"]
    for found in texts[1:]:
        if len(lines[-1]) + len(found) + 3 > _SHOWN:
            lines.append(found)
        else:
            lines[-1] = f"{lines[-1]} · {found}"
    return tuple(lines)


def assemble(
    clips: Sequence[Clip], vary: str, tail: Sequence[str], *, title: str = ""
) -> CompiledAction:
    """The clips as one ``CompiledAction``: shared settings as changes, the varied one on each clip.

    A shared setting can resolve differently per clip (a length on two engines), so each clip records its own. A
    setting only some clips have (a picture's own motion words) is listed for the ones that have it.
    """

    first = clips[0]
    shared = [key for key in LABELS if key != vary and any(key in clip.shown for clip in clips)]
    changes: list[dict[str, str]] = []
    for key in shared:
        having = [clip for clip in clips if key in clip.shown]
        change = _change(having[0], key)
        change["to"] = short(" · ".join(dict.fromkeys(clip.shown[key] for clip in having)))
        if any(clip.was.get(key, ("", ""))[1] == "clamped" for clip in clips):
            change["note"] = "clamped"
        changes.append(change)
    records = []
    for clip in clips:
        own = [f"{LABELS[vary]} {_varied(clip, vary)}"] if vary else []
        metadata = {
            **clip.record.extra_metadata,
            PHONE_SETTINGS_KEY: dict(clip.values),
            PHONE_SETTINGS_VERSION_KEY: SETTINGS_VERSION,
            PHONE_SETTINGS_CHANGES_KEY: [
                *own,
                *(_line(_change(clip, key)) for key in shared if key in clip.shown),
            ],
        }
        records.append(
            with_provenance_metadata(clip.record, metadata) if clip.values or vary else clip.record
        )
    headline = first.headline
    if vary:
        headline = f"{len(clips)} clips, differing only in {LABELS[vary].lower()}."
    varies = _varies(LABELS[vary], [_varied(clip, vary) for clip in clips]) if vary else ()
    sentences = tuple(dict.fromkeys(c.attestation_text for c in clips if c.attestation_text))
    arrives = (
        "The clips arrive as one group; compare them there."
        if vary
        else "The clip comes back to the inbox when it is published."
    )
    warnings: dict[Any, PolicyWarning] = {}
    for clip in clips:
        warnings.update({item.key: item for item in clip.warnings})

    def require_current() -> None:
        for clip in clips:
            clip.require_current()

    return CompiledAction(
        tuple(records),
        tuple(short(line) for line in (headline, *varies, *tail, *sentences, arrives)),
        tuple(warnings.values()),
        tuple(part for clip in clips for part in clip.identity),
        reprocess=False,
        kind="video",
        require_current=require_current,
        changes=tuple(changes),
        settings={
            key: next(clip.values[key] for clip in clips if key in clip.values) for key in shared
        },
        settings_version=SETTINGS_VERSION,
        title=title,
    )


def group_descriptor(name: str, position: int, count: int, batch_id: str) -> dict[str, Any]:
    """The ``stablenew.batch.v1`` descriptor of a clip in a named batch: History shows one Video Workflow batch and the
    phone's inbox one group. ``position`` is the picture's place in the selection (a skipped one leaves a gap)."""

    return {
        "schema": _BATCH_SCHEMA,
        "batch_id": batch_id,
        "batch_kind": _BATCH_KIND,
        "source_index": position,
        "source_count": count,
        "name": name,
    }


def again_group_name(count: int) -> str:
    """BATCH-CONTINUE: the name of the Review batch that Again with changes makes of many selected clips."""

    return f"Clips again · {count} {'clip' if count == 1 else 'clips'}"


def batch_descriptor(vary: str, position: int, count: int, batch_id: str) -> dict[str, Any] | None:
    if not vary:
        return None
    return group_descriptor(f"{GROUP_NAME}: {LABELS[vary]}", position, count, batch_id)


def attested(record: Any, workflow_id: str) -> tuple[Any, str, str]:
    """``(record with the confirmation, the sentence, its version)``; the tick was checked before."""

    found = declared_attestation(workflow_id)
    if found is None:
        return record, "", ""
    return with_attestation(record, attestation_record(found)), found.text, found.version


def distinct(clips: Sequence[Clip]) -> None:
    if len({clip.identity for clip in clips}) != len(clips):
        raise ActionRefused("no_change")  # two of them would be the same clip


__all__ = [
    "GROUP_NAME",
    "Clip",
    "again_group_name",
    "assemble",
    "attested",
    "batch_descriptor",
    "distinct",
    "group_descriptor",
    "short",
]
