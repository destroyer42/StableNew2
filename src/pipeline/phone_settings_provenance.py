"""PHONE-REWORK-KNOBS: how a job records the settings a phone changed.

The compilers put these keys into ``provenance.metadata`` (Replay keeps them), the executor copies them into each stage
manifest, and "More info" and the phone's compare view show the change lines. Nothing here decides anything.

PHONE-CONTROL (design 5.6) adds one block beside them, ``phone_control``: what the phone asked for, written on each job
at admission so History, Learning and Replay can read it. It carries ids, keys and values, never a path.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: ``{key: value}`` the phone changed.
PHONE_SETTINGS_KEY = "phone_settings"
#: The version of the descriptor set the values were chosen under.
PHONE_SETTINGS_VERSION_KEY = "phone_settings_version"
#: The same changes as the phone was shown them: "Denoise 0.35 → 0.55".
PHONE_SETTINGS_CHANGES_KEY = "phone_settings_changes"
_KEYS = (PHONE_SETTINGS_KEY, PHONE_SETTINGS_VERSION_KEY, PHONE_SETTINGS_CHANGES_KEY)
PHONE_CONTROL_KEY = "phone_control"


def phone_control_block(
    *,
    kind: str,
    name: str,
    settings: Mapping[str, Any],
    settings_version: int | None,
    clamped: list[str],
    references: Mapping[str, Any],
) -> dict[str, Any]:
    """``kind`` is the record kind, ``name`` the action or control; ``references`` are ``recipe``, ``assist`` and
    ``variants`` as the request named them."""

    return {
        "surface": "phone",
        "kind": kind,
        "name": name,
        "settings": dict(settings),
        **({"settings_version": settings_version} if settings_version else {}),
        "clamped": list(clamped),
        **references,
        "deferred": False,
    }


def job_control_block(block: Mapping[str, Any], index: int, count: int) -> dict[str, Any]:
    """The block of job ``index`` of ``count``: with one job a variant, each records its place among them."""

    found = dict(block)
    variants = found.get("variants")
    if isinstance(variants, Mapping) and len(variants.get("values", ())) == count:
        found["variants"] = {"key": variants["key"], "index": index + 1, "of": count}
    return found


def phone_settings_block(metadata: Any) -> dict[str, Any]:
    """The recorded keys of a job's metadata, or ``{}`` when it was not adjusted."""

    if not isinstance(metadata, Mapping) or not metadata.get(PHONE_SETTINGS_KEY):
        return {}
    return {key: metadata[key] for key in _KEYS if key in metadata}


def phone_settings_text(metadata: Any) -> str:
    """The recorded changes as one line, or ``""``."""

    lines = metadata.get(PHONE_SETTINGS_CHANGES_KEY) if isinstance(metadata, Mapping) else None
    if not isinstance(lines, list | tuple):
        return ""
    return " · ".join(str(line) for line in lines if str(line).strip())


#: PHONE-BATCH PB-3b: the group the pictures of one batched Tweak prompt arrive in (the phone's inbox groups by it).
PHONE_BATCH_KEY = "phone_batch"
PHONE_BATCH_SCHEMA = "stablenew.phone-batch.v1"
_PHONE_BATCH_NAME = 120


def phone_batch_block(batch_id: str, name: str) -> dict[str, Any]:
    """``{schema, batch_id, name}`` as a job records it under ``phone_batch``. The name never holds prompt words."""

    return {
        "schema": PHONE_BATCH_SCHEMA,
        "batch_id": batch_id,
        "name": name[:_PHONE_BATCH_NAME],
    }


def read_phone_batch(metadata: Any) -> tuple[str, str] | None:
    """``(batch id, name)`` of the phone batch a job belongs to, or ``None``.

    The block counts only while it agrees with the job's own ``phone_control`` reference: a job made from a batched
    picture carries its source's block in its metadata, and is no member of that batch unless its own request named it.
    """

    if not isinstance(metadata, Mapping):
        return None
    block, own = metadata.get(PHONE_BATCH_KEY), metadata.get(PHONE_CONTROL_KEY)
    if not isinstance(block, Mapping) or block.get("schema") != PHONE_BATCH_SCHEMA:
        return None
    batch_id, name = block.get("batch_id"), block.get("name")
    named = own.get("batch") if isinstance(own, Mapping) else None
    if not isinstance(batch_id, str) or not isinstance(name, str) or not name.strip():
        return None
    if not isinstance(named, Mapping) or named.get("id") != batch_id:
        return None
    return batch_id, name
