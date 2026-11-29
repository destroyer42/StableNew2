"""Settings descriptors (design 5.2): the one shape every phone form is drawn from and checked against.

A set is ``{target, settings_version, settings, hint?, action?}``. The PC builds it from the bounds its compilers
already use; the phone draws the kinds it knows and ignores any other, so a new control needs no phone change.
``validate.validate_settings`` reads the same shape, so no bound is written twice.

Pure functions; no I/O.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

#: ``fixed`` is shown read-only and never sent; ``default`` is the value and ``help`` why.
KINDS = ("number", "integer", "choice", "seed", "text", "toggle", "attest", "fixed")
#: The schema's transport bounds (design 5.1), not quotas.
MAX_SETS = 40
MAX_SETTINGS = 40
MAX_CHOICES = 200
_UNSET = object()


def choice_entry(
    choice_id: str, label: str | None = None, warnings: Sequence[int] = ()
) -> dict[str, Any]:
    """``{id, label, warnings}``: the shape every choice list takes (the RG-160 model shape)."""

    return {"id": choice_id, "label": label or choice_id, "warnings": list(warnings)}


def entry(
    key: str,
    label: str,
    kind: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    step: float | None = None,
    choices: Iterable[Any] | None = None,
    default: Any = _UNSET,
    max_length: int | None = None,
    help: str = "",  # noqa: A002 - the wire member's own name
    group: str = "",
    unit: str = "",
) -> dict[str, Any]:
    """One setting; what does not apply is left out. ``group`` is ``basic`` (the default) or ``advanced``."""

    if kind not in KINDS:
        raise ValueError(f"unknown setting kind: {kind}")
    built: dict[str, Any] = {"key": key, "label": label, "kind": kind}
    for name, value in (("min", minimum), ("max", maximum), ("step", step)):
        if value is not None:
            built[name] = value
    if choices is not None:
        built["choices"] = list(choices)[:MAX_CHOICES]
    if max_length is not None:
        built["max_length"] = max_length
    if default is not _UNSET:
        built["default"] = default
    for name, text in (("help", help), ("group", group), ("unit", unit)):
        if text:
            built[name] = text
    return built


def setting_set(
    target: str,
    settings: Sequence[dict[str, Any]],
    *,
    version: int,
    hint: str = "",
    action: str = "",
) -> dict[str, Any]:
    """A set for ``target``: an item action (then ``action`` names it too) or an item-less control."""

    built: dict[str, Any] = {
        "target": target,
        "settings_version": version,
        "settings": list(settings)[:MAX_SETTINGS],
    }
    if hint:
        built["hint"] = hint
    if action:
        built["action"] = action
    return built


__all__ = [
    "KINDS",
    "MAX_CHOICES",
    "MAX_SETS",
    "MAX_SETTINGS",
    "choice_entry",
    "entry",
    "setting_set",
]
