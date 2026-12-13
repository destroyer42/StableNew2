"""Log how long StableNew took from process start to its window appearing and to the first idle moment."""

from __future__ import annotations

import logging
import time
from typing import Any

import psutil

logger = logging.getLogger(__name__)


def _log_elapsed(label: str) -> None:
    try:
        started = psutil.Process().create_time()
    except (psutil.Error, OSError):
        logger.debug("Startup timing: the process start time is not available", exc_info=True)
        return
    logger.info("Startup timing: %s after %d ms", label, (time.time() - started) * 1000)


def log_startup_timings(root: Any) -> None:
    """Write both timing lines once: when ``root`` is first mapped, then at the first idle moment after that."""

    shown = False

    def on_map(event: Any) -> None:
        nonlocal shown
        # Every child's <Map> also reaches a binding on the root window.
        if shown or event.widget is not root:
            return
        shown = True
        _log_elapsed("window shown")
        root.after_idle(lambda: _log_elapsed("first idle"))

    root.bind("<Map>", on_map, add="+")
