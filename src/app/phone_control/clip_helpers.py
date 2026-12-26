"""PHONE-HELPERS: the phone's Wan2.2 helper LoRA choice (WAN-LORA), beside the clip settings.

The request carries it as flat settings: ``helper_1`` and ``helper_2`` (a pinned helper's id, or ``none``), each with
``helper_N_high`` and ``helper_N_low`` strengths. With none of them the clip is as before (no helper on a new clip; the
parent's on "Again with changes"); with any of them they say the whole choice. This module only turns them into the
form's own slots; the desktop's validator (``src/video/wan_helper_loras.py``) decides what is allowed, and a refusal
says why in its words. Which helpers exist and which workflows take them is published in the ``engines`` section.
VARY-HELPERS: "Try variants" may also differ in ``helper_1`` (which helper takes the first place) or in
``helper_N_strength`` (one helper's ``high/low`` pair, written as ``0.9/0.6``). Each clip's choice is turned into the
flat settings above, so the same validator decides it.

Pure; no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from src.app.phone_control.descriptors import setting_set
from src.app.phone_control.plan import ActionRefused
from src.utils import review_gateway_flags as gateway_flags
from src.video.wan_helper_loras import (
    HALVES,
    HELPER_WORKFLOWS,
    MAX_HELPER_SLOTS,
    helper_by_id,
    helper_lora_projection,
    resolve_helper_loras,
)

#: The gateway part that takes the catalog in the ``engines`` section and ``info.helpers``.
HELPERS_FEATURE: Final = gateway_flags.CLIP_HELPERS
#: The step the phone's strength controls move in.
STRENGTH_STEP: Final = 0.1
NO_HELPER: Final = "none"
_SLOT_KEYS: Final = tuple(f"helper_{n}" for n in range(1, MAX_HELPER_SLOTS + 1))
KEYS: Final = frozenset(
    key for slot in _SLOT_KEYS for key in (slot, *(f"{slot}_{half}" for half in HALVES))
)
#: VARY-HELPERS: what variants may differ in, with how the summary names each.
VARIED_LABELS: Final = {
    _SLOT_KEYS[0]: "Helper",
    **{
        f"{slot}_strength": "Helper strength" if n == 0 else f"Helper {n + 1} strength"
        for n, slot in enumerate(_SLOT_KEYS)
    },
}
#: The token an engine's ``supports`` carries when this PC can vary its helpers.
VARY_TOKEN: Final = "vary_helpers"
#: The token an engine's ``supports`` carries when a new clip starts with helpers: the first ``slots`` listed helpers
#: at their listed strength (``default_helper_slots``).
DEFAULT_TOKEN: Final = "default_helpers"


def catalog(specs: Sequence[Any]) -> dict[str, Any] | None:
    """What the ``engines`` section publishes: the desktop form's projection, the step, and every workflow version
    that takes helpers (a finished clip may have run one the phone does not offer for a new clip)."""

    found = next(filter(None, (helper_lora_projection(spec) for spec in specs)), None)
    if found is None:
        return None
    # The starting choice is per engine and said by ``DEFAULT_TOKEN``; the section's schema has no member for it.
    found.pop("default_slots", None)
    found.pop("missing_defaults", None)
    return {
        **found,
        "step": STRENGTH_STEP,
        "workflows": [f"{workflow} {version}" for workflow, version in sorted(HELPER_WORKFLOWS)],
    }


def split(asked: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """``(the other settings, the form's slots)``; ``None`` slots when the phone said nothing about helpers."""

    rest = {key: value for key, value in asked.items() if key not in KEYS}
    given = {key: value for key, value in asked.items() if key in KEYS}
    if not given:
        return rest, None
    slots = []
    for slot in _SLOT_KEYS:
        helper = given.get(slot, NO_HELPER)
        strengths = {half: given[f"{slot}_{half}"] for half in HALVES if f"{slot}_{half}" in given}
        if helper != NO_HELPER:
            slots.append({"helper": helper, **strengths})
    return rest, slots


def _pair(value: Any) -> tuple[Any, Any]:
    """The two strengths of ``"0.9/0.6"``; anything else is left for ``checked`` to refuse."""

    parts = value.split("/") if isinstance(value, str) else []
    if len(parts) != len(HALVES):
        return str(value), str(value)
    found: list[Any] = []
    for part in parts:
        try:
            found.append(float(part))
        except ValueError:
            found.append(part)
    return found[0], found[1]


def arms(
    action: str,
    base: Mapping[str, Any],
    key: str,
    values: Sequence[Any],
    held: Sequence[Mapping[str, Any]],
    version: int,
) -> list[dict[str, Any]]:
    """One settings mapping per value of a helper variable. ``held`` is what the clips start from when the phone said
    nothing about helpers ("Again with changes": the source clip's own)."""

    start = dict(base)
    if not KEYS & start.keys():
        for name, slot in zip(_SLOT_KEYS, held, strict=False):
            start[name] = slot["helper"]
            start.update({f"{name}_{half}": slot[half] for half in HALVES})
    if key == _SLOT_KEYS[0]:
        for half in HALVES:  # each helper runs at its own default strengths
            start.pop(f"{key}_{half}", None)
        return [{**start, key: value} for value in values]
    slot_key = key.removesuffix("_strength")
    if start.get(slot_key, NO_HELPER) == NO_HELPER:
        raise refusal(action, "Choose a helper first.", version)
    halves = [f"{slot_key}_{half}" for half in HALVES]
    return [{**start, **dict(zip(halves, _pair(value), strict=True))} for value in values]


def show_varied(
    key: str,
    asked: Mapping[str, Any],
    record: Sequence[Mapping[str, Any]],
    values: dict[str, Any],
    shown: dict[str, str],
    was: dict[str, tuple[str, str]],
) -> None:
    """Say a variant clip's own helper (or its strengths) under ``key``, and any other helper as a shared setting."""

    if key not in VARIED_LABELS:
        return
    wanted = asked.get(key.removesuffix("_strength"), NO_HELPER)
    mine = [slot for slot in record if slot["helper"] == wanted]
    others = [slot for slot in record if slot["helper"] != wanted]
    values[key] = (
        wanted
        if key == _SLOT_KEYS[0] or not mine
        else "/".join(f"{mine[0][half]:g}" for half in HALVES)
    )
    shown[key] = text(mine) if mine else "None"
    if others:
        values["helpers"] = shown["helpers"] = text(others)
        was["helpers"] = ("", "")
    else:
        for found in (values, shown, was):
            found.pop("helpers", None)


def refusal(action: str, why: str, version: int) -> ActionRefused:
    """``setting_invalid`` with the validator's own words, shown by the phone."""

    return ActionRefused(
        "setting_invalid",
        settings=setting_set(action, [], version=version, action=action, hint=why[:200]),
    )


def checked(
    action: str, spec: Any, slots: Sequence[Mapping[str, Any]], version: int
) -> list[dict[str, Any]]:
    """The frozen record the builder will make of ``slots`` (empty for none), or a refusal saying why."""

    for slot in slots:
        # A number from the phone is compared as the number it is: ``True`` or text is not a strength.
        if any(
            isinstance(slot[half], bool) or not isinstance(slot[half], int | float)
            for half in HALVES
            if half in slot
        ):
            raise refusal(action, "A helper strength must be a number.", version)
    try:
        return resolve_helper_loras(spec, list(slots)) or []
    except ValueError as wrong:
        raise refusal(action, str(wrong), version) from wrong


def text(record: Sequence[Mapping[str, Any]]) -> str:
    """How a summary reads a frozen record: ``Name 0.9/0.6 + Name 0.6/0`` (high/low), or ``none``."""

    parts = []
    for slot in record:
        helper = helper_by_id(slot.get("helper"))
        name = helper.label if helper is not None else str(slot.get("helper"))
        parts.append(f"{name} {slot.get('high') or 0:g}/{slot.get('low') or 0:g}")
    return " + ".join(parts) or NO_HELPER


__all__ = [
    "HELPERS_FEATURE",
    "KEYS",
    "NO_HELPER",
    "STRENGTH_STEP",
    "VARIED_LABELS",
    "VARY_TOKEN",
    "arms",
    "catalog",
    "checked",
    "refusal",
    "show_varied",
    "split",
    "text",
]
