"""VIDEO-LORA-LTX25: the phone's LTX-2 LoRA choice on a new clip, beside the helper LoRAs of Wan.

The request carries two flat settings, ``ltx_lora`` (a file name from the ``engines`` section's list, or ``none``) and
``ltx_lora_strength``.  This module turns them into the form's own slot; the desktop's validator
(``src/video/ltx25_loras.py``) decides what is allowed, and a refusal says why in its words.  The list the phone is
offered is the one the PC form shows (``available_ltx_loras``), only the files that say they are for LTX-2.

Pure but for the registry the resolver reads; tests inject fakes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from src.app.phone_control.clip_helpers import refusal
from src.video.ltx25_loras import (
    LTX_LORA_WORKFLOWS,
    available_ltx_loras,
    ltx_lora_projection,
    resolve_ltx_loras,
)

NAME_KEY: Final = "ltx_lora"
STRENGTH_KEY: Final = "ltx_lora_strength"
KEYS: Final = frozenset({NAME_KEY, STRENGTH_KEY})
NO_LORA: Final = "none"
STRENGTH_STEP: Final = 0.1


def catalog(
    specs: Sequence[Any],
    loader: Callable[[], list[dict[str, Any]]] | None = None,
) -> dict[str, Any] | None:
    """What the ``engines`` section publishes, or None when no workflow takes the slot."""

    found = next(filter(None, (ltx_lora_projection(spec) for spec in specs)), None)
    if found is None:
        return None
    try:
        rows = (loader or available_ltx_loras)()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RuntimeError,
    ):  # an unreadable registry leaves the list empty, never the section
        rows = []
    return {
        **found,
        "step": STRENGTH_STEP,
        "loras": [row["name"] for row in rows if row["fits"]],
        "not_listed": sum(1 for row in rows if not row["fits"]),
        "workflows": [f"{workflow} {version}" for workflow, version in sorted(LTX_LORA_WORKFLOWS)],
    }


def split(asked: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """``(the other settings, the form's slots)``; ``None`` slots when the phone said nothing about a LoRA."""

    rest = {key: value for key, value in asked.items() if key not in KEYS}
    given = {key: value for key, value in asked.items() if key in KEYS}
    if not given:
        return rest, None
    name = given.get(NAME_KEY, NO_LORA)
    if name in (NO_LORA, "", None):
        return rest, []
    slot: dict[str, Any] = {"name": name}
    if STRENGTH_KEY in given:
        slot["strength"] = given[STRENGTH_KEY]
    return rest, [slot]


def checked(
    action: str,
    spec: Any,
    slots: Sequence[Mapping[str, Any]],
    version: int,
    resolver: Callable[[str], Any] | None = None,
) -> list[dict[str, Any]]:
    """The frozen record the builder will make of ``slots`` (empty for none), or a refusal saying why."""

    for slot in slots:
        if not isinstance(slot.get("name"), str) or (
            "strength" in slot
            and (
                isinstance(slot["strength"], bool) or not isinstance(slot["strength"], int | float)
            )
        ):
            raise refusal(
                action, "Choose a LoRA file by name; its strength must be a number.", version
            )
    try:
        return resolve_ltx_loras(spec, list(slots), resolver) or []
    except ValueError as wrong:
        raise refusal(action, str(wrong), version) from wrong


def text(record: Sequence[Mapping[str, Any]]) -> str:
    return " + ".join(f"{slot['name']} {slot['strength']:g}" for slot in record) or NO_LORA


__all__ = ["KEYS", "NAME_KEY", "NO_LORA", "STRENGTH_KEY", "catalog", "checked", "split", "text"]
