"""The most hires steps a job may run: the limit the PC's Hires steps box has, kept on the run side too."""

from __future__ import annotations

from typing import Any, Final

from src.utils.shared_ranges import MAX_STEPS

#: The name a cut carries in a job's list of changed settings.
HIRES_STEPS_SETTING: Final = "hr_second_pass_steps"


def allowed_hires_steps(value: Any) -> Any:
    """``value``, or the limit when it is a number above it. Anything else is left for the engine to judge."""

    try:
        return MAX_STEPS if float(value) > MAX_STEPS else value
    except (TypeError, ValueError):
        return value


def cap_hires_steps(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Cut a job's hires steps to the limit (in place) when hires fix is on.

    ``changes`` receives one ``{"setting", "from", "to"}`` record per distinct change, for the job's notice.
    """

    # Imported here: the lock lives with the engines, which use this module's limit.
    from src.image_backends.forge_zimage_profile import turbo_lock_selected

    sections = [item for item in (config, config.get("txt2img")) if isinstance(item, dict)]
    block = config.get("hires_fix")
    block = block if isinstance(block, dict) else {}
    enabled = bool(block.get("enabled")) or any(
        section.get("enable_hr") or section.get("hires_enabled") for section in sections
    )
    if not enabled or turbo_lock_selected(config) is not None:  # a locked model sets its own steps
        return config
    slots = [(section, key) for section in sections for key in (HIRES_STEPS_SETTING, "hires_steps")]
    for section, key in (*slots, (block, "steps")):
        value = section.get(key)
        cut = allowed_hires_steps(value)
        if cut == value:
            continue
        record = {"setting": HIRES_STEPS_SETTING, "from": value, "to": cut}
        if changes is not None and record not in changes:
            changes.append(record)
        section[key] = cut
    return config


def swap_unsupported_values(
    config: dict[str, Any], changes: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Every swap a job without an exact profile gets when it is compiled: the variation seed, then the hires steps."""

    from src.image_backends.model_policy import drop_unsupported_seed_variation

    return cap_hires_steps(drop_unsupported_seed_variation(config, changes), changes)


__all__ = [
    "HIRES_STEPS_SETTING",
    "allowed_hires_steps",
    "cap_hires_steps",
    "swap_unsupported_values",
]
