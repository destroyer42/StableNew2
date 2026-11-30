"""Batch size and batch runs for the state-fallback job path (owner decision, 2026-11-30).

They come from the same GUI state the pack path compiles: the ``pipeline`` section of the run-config projection
(``images_per_prompt`` and ``loop_count``). A value the GUI does not hold, or one that is not a positive whole
number, takes the ``BatchSettings`` default and is logged. Output settings are not read here.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from src.gui_v2.adapters.config_adapter_v26 import GuiConfigAdapterV26
from src.pipeline.job_models_v2 import BatchSettings

_logger = logging.getLogger(__name__)


def _positive(section: Mapping[str, Any], key: str, default: int) -> int:
    raw = section.get(key)
    if raw is None or raw == "":
        _logger.info("State-fallback batch: pipeline.%s is not set, using %d", key, default)
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if value < 1:
        _logger.warning(
            "State-fallback batch: pipeline.%s=%r is not usable, using %d", key, raw, default
        )
        return default
    return value


def batch_settings_from_state(app_state: Any | None) -> BatchSettings:
    """The batch settings the GUI currently holds, or the defaults for the values it does not."""

    run_config = (
        GuiConfigAdapterV26(app_state).get_run_config_projection() if app_state is not None else {}
    )
    section = run_config.get("pipeline")
    if not isinstance(section, Mapping):
        section = {}
    defaults = BatchSettings()
    return BatchSettings(
        batch_size=_positive(section, "images_per_prompt", defaults.batch_size),
        batch_runs=_positive(section, "loop_count", defaults.batch_runs),
    )
