"""UXM-05: settings a job carries that its picture engine never reads. The one table of them.

Owner's rule (2026-12-24): such a setting stays where it is and is marked "not used"; making it work or removing it is
decided per setting. ``tests/pipeline/test_unread_settings.py`` sends each entry through the engine's real request code
with the setting on and off: when an engine starts to read one, that test fails and the entry goes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from src.image_backends.image_backend_types import (
    A1111_IMAGE_BACKEND_ID,
    FORGE_IMAGE_BACKEND_ID,
    resolve_image_backend_id,
)

_WEBUI = (FORGE_IMAGE_BACKEND_ID, A1111_IMAGE_BACKEND_ID)


@dataclass(frozen=True, slots=True)
class UnreadSetting:
    name: str
    label: str
    engines: tuple[str, ...]
    #: The stage whose request leaves it out.
    stage: str
    #: Whether the job's configuration sets it (an untouched default is not worth a line).
    is_set: Callable[[Mapping[str, Any]], bool]


def _aesthetic(config: Mapping[str, Any]) -> bool:
    section = config.get("aesthetic")
    return isinstance(section, Mapping) and bool(section.get("enabled"))


def _global_negative_off(config: Mapping[str, Any]) -> bool:
    """The request adds the words whatever the switch says, so only "off" is not followed."""

    pipeline = config.get("pipeline")
    return (
        isinstance(pipeline, Mapping)
        and pipeline.get("apply_global_negative_img2img") is False
        and bool(str(config.get("global_negative_prompt") or "").strip())
    )


def _variation(config: Mapping[str, Any]) -> bool:
    return bool(config.get("subseed_strength"))


UNREAD: tuple[UnreadSetting, ...] = (
    UnreadSetting("aesthetic", "Aesthetic settings", _WEBUI, "txt2img", _aesthetic),
    UnreadSetting(
        "global_negative_img2img",
        "Global negative words off for picture to picture",
        _WEBUI,
        "img2img",
        _global_negative_off,
    ),
    UnreadSetting(
        "variation_img2img",
        "Variation seed for picture to picture",
        _WEBUI,
        "img2img",
        _variation,
    ),
)
LABELS: Mapping[str, str] = {item.name: item.label for item in UNREAD}


def unread_settings(record: Any) -> tuple[str, ...]:
    """The table's names that ``record`` sets and its engine will not read."""

    engine = resolve_image_backend_id(record.backend_options)
    stages = {stage.stage_type for stage in record.stages if stage.enabled}
    config = record.config
    return tuple(
        item.name
        for item in UNREAD
        if engine in item.engines and item.stage in stages and item.is_set(config)
    )


__all__ = ["LABELS", "UNREAD", "UnreadSetting", "unread_settings"]
