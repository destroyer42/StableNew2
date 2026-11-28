"""PHONE-REWORK-KNOBS: how a job records the settings a phone changed.

The compilers put these keys into ``provenance.metadata`` (Replay keeps them), the executor copies them into each stage
manifest, and "More info" and the phone's compare view show the change lines. Nothing here decides anything.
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
