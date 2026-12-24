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
from src.utils.picker_order import in_picker_order
from src.video.ltx25_loras import (
    LTX_LORA_RECIPE_NAME,
    LTX_LORA_RECIPE_SHA,
    LTX_LORA_RECIPE_STRENGTH,
    LTX_LORA_WORKFLOWS,
    available_ltx_loras,
    ltx_lora_projection,
    resolve_ltx_loras,
)

NAME_KEY: Final = LTX_LORA_RECIPE_NAME
STRENGTH_KEY: Final = LTX_LORA_RECIPE_STRENGTH
#: Held by a recipe only; the PC writes it (``settled``) and the phone never sees it.
HASH_KEY: Final = LTX_LORA_RECIPE_SHA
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
        "loras": in_picker_order(row["name"] for row in rows if row["fits"]),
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


def shown(values: Mapping[str, Any]) -> dict[str, Any]:
    """A recipe's ``values`` as the phone may be told them: without the file's hash."""

    return {key: value for key, value in values.items() if key != HASH_KEY}


def settled(
    target: str,
    spec: Any,
    values: Mapping[str, Any],
    given: Mapping[str, Any],
    previous: Mapping[str, Any],
    version: int,
) -> dict[str, Any]:
    """The recipe's checked ``values`` with its LoRA held to one exact file, or a refusal saying why.

    ``given`` is what was sent. A hash in it is the form's own (empty: a fresh pick, so the file as it is now); without
    one the recipe's earlier hash stays while the LoRA does. A LoRA nobody touched is not looked up again."""

    rest = {key: value for key, value in values.items() if key != HASH_KEY}
    name = given.get(NAME_KEY, rest.get(NAME_KEY))
    if name in (None, "", NO_LORA):
        if name is not None:
            rest.pop(STRENGTH_KEY, None)
        return rest
    held = previous.get(HASH_KEY) if previous.get(NAME_KEY) == name else None
    wanted = given.get(HASH_KEY, held)
    if wanted == previous.get(HASH_KEY):
        wanted = held  # an editor carried the old hash along to another LoRA
    if held and wanted == held and rest.get(STRENGTH_KEY) == previous.get(STRENGTH_KEY):
        return {**rest, NAME_KEY: name, HASH_KEY: held}
    slot = {"name": name, "strength": rest.get(STRENGTH_KEY), "sha256": wanted}
    [record] = checked(
        target, spec, [{key: value for key, value in slot.items() if value}], version
    )
    return {**rest, NAME_KEY: name, HASH_KEY: record["sha256"]}


def text(record: Sequence[Mapping[str, Any]]) -> str:
    return " + ".join(f"{slot['name']} {slot['strength']:g}" for slot in record) or NO_LORA


__all__ = [
    "HASH_KEY",
    "KEYS",
    "NAME_KEY",
    "NO_LORA",
    "STRENGTH_KEY",
    "catalog",
    "checked",
    "settled",
    "split",
    "text",
]
