"""PMF-2: the ``pack_settings`` section and the run's settings its model does not use (design sections 6 and 9).

Per model family of the PC (``pack_fit.family_policies``, the families of the pack marks) the run_pack settings it does
not use, its fixed values and its checkpoints, all read from its ``ModelPolicy`` through ``pack_model_settings``; and,
at compile time, which asked settings the run's own model does not use, so they never reach a job. Nothing is written.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from src.assets.hidden_checkpoints import is_hidden
from src.prompting.pack_model_settings import settings_fit

log = logging.getLogger(__name__)

READ_ERRORS = (OSError, ValueError, TypeError, KeyError, LookupError, AttributeError, RuntimeError)


def resources_of(context: Any) -> Mapping[str, Any]:
    """The backend's lists, or none when they cannot be read (then no family is known)."""

    try:
        return dict(context.host.gateway_resources())
    except READ_ERRORS as error:
        log.debug("No backend lists for the pack settings (%s)", type(error).__name__)
        return {}


def not_applied(model_name: str, values: Mapping[str, Any]) -> tuple[str, ...]:
    """The asked settings ``model_name`` does not use (its policy decides; an unidentified model uses all)."""

    from src.app.phone_control.pack_fit import _resolve

    try:
        model_policy = _resolve(model_name)
    except READ_ERRORS:
        return ()
    return settings_fit(model_policy, list(values)).hidden


def settings_body(
    form: Mapping[str, Any],
    resources: Mapping[str, Any],
    context: Any = None,
    families: Sequence[Any] | None = None,
) -> dict[str, Any]:
    """The section's body: per model family the keys of ``form`` (the run_pack set) it does not use, its fixed values
    and the Checkpoint choice ids of that family. A phone page without it shows the whole set, as before."""

    from src.app.phone_control.run_pack import _shown

    shown = form["settings"]
    keys = [item["key"] for item in shown]
    labels = {item["key"]: item["label"] for item in shown}
    found: dict[str, Any] = {}
    resolve = _family_of(resources)
    for family, model_policy, _checkpoint in (
        model_families(context) if families is None else families
    ):
        fit = settings_fit(model_policy, keys)
        found[family] = {
            "label": str(model_policy.display_name or family)[:60],
            "hidden": list(fit.hidden),
            "fixed": [
                {"key": key, "label": labels[key], "value": _shown(value)[:40]}
                for key, value in fit.fixed
            ],
            "checkpoints": [choice for choice, name in resolve.items() if name == family],
        }
    return {"settings_version": form["settings_version"], "models": found}


def step_choices(resources: Mapping[str, Any], context: Any) -> dict[str, Any]:
    """The ``step_choices`` section's body: the checkpoints that offer two plain step choices (Qwen-Image 20B), and
    whether the PC's current one does."""

    from src.app.phone_control.run_pack import _named
    from src.image_backends.comfy_qwen_image_profile import step_choices_for_model

    options: tuple[tuple[int, str], ...] = ()
    checkpoints: list[str] = []
    for choice, name in _named(resources, "model").items():
        if not is_hidden(name) and (found := step_choices_for_model(name)):
            options = found
            checkpoints.append(choice)
    current = getattr(getattr(context, "host", None), "current_checkpoint", None)
    try:
        current_has = bool(callable(current) and step_choices_for_model(current()))
    except READ_ERRORS:
        current_has = False
    return {
        "options": [{"value": value, "label": label} for value, label in options],
        "checkpoints": checkpoints,
        "current": current_has,
    }


def _family_of(resources: Mapping[str, Any]) -> dict[str, str]:
    """Checkpoint choice id -> its family (identified ones only), through the same resolver as the pack marks."""

    from src.app.phone_control.pack_fit import _resolve
    from src.app.phone_control.run_pack import _named
    from src.image_backends.model_policy import FAMILY_UNKNOWN

    found: dict[str, str] = {}
    for choice, name in _named(resources, "model").items():
        if is_hidden(name):
            continue
        try:
            family = str(_resolve(name).family or "")
        except READ_ERRORS:
            continue
        if family and family != FAMILY_UNKNOWN:
            found[choice] = family
    return found


def model_families(context: Any) -> list[tuple[str, Any, str]]:
    """The PC's model families, as the pack marks list them (``pack_fit``); none when they cannot be read."""

    from src.app.phone_control.pack_fit import _checkpoints, _resolve, family_policies

    if context is None:
        return []
    try:
        return family_policies(_checkpoints(context), _resolve)
    except READ_ERRORS as error:
        log.debug("No model families for the pack settings (%s)", type(error).__name__)
        return []


__all__ = ["model_families", "not_applied", "resources_of", "settings_body", "step_choices"]
