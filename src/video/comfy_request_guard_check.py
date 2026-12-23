"""Check that the ComfyUI StableNew started answers local requests only (COMFY-REQUEST-GUARD).

The guard is a StableNew-owned file ComfyUI loads (``comfy_nodes/stablenew/stablenew_request_guard.py``).  This asks for
a harmless read-only route under a name that is not this computer and expects the guard's own refusal.  It only logs:
ComfyUI is used either way.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

import requests

from src.video.comfy_healthcheck import SYSTEM_STATS_PATH

logger = logging.getLogger(__name__)

GUARD_FILE = "stablenew_request_guard.py"
GUARD_HEADER = "X-StableNew-Request-Guard"
_PROBE_HOST = "stablenew-guard-check.invalid"
_TIMEOUT_SECONDS = 5.0
NOT_ACTIVE = (
    "ComfyUI's request guard is not active, so ComfyUI does not check who sends it requests. "
    "Restart ComfyUI from StableNew; if this stays, look for stablenew_request_guard.py in ComfyUI's log."
)
NOT_CONFIRMED = "StableNew could not confirm that ComfyUI's request guard is active. Restart ComfyUI to check again."


def request_guard_warning(base_url: str, installed: Mapping[str, str]) -> str | None:
    """The warning to log, or ``None`` only when the guard itself refused the probe.

    ``installed`` is what was verified in ComfyUI's node folder at launch; without the guard's file nothing is sent.
    """

    if GUARD_FILE not in installed:
        return NOT_ACTIVE
    try:
        response = requests.get(
            base_url.rstrip("/") + SYSTEM_STATS_PATH,
            headers={"Host": _PROBE_HOST},
            timeout=_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
    except requests.RequestException:  # an unanswered check is reported, never taken as a pass
        logger.debug("ComfyUI request guard check failed", exc_info=True)
        return NOT_CONFIRMED
    if response.status_code == 403 and response.headers.get(GUARD_HEADER):
        return None
    return NOT_ACTIVE


def log_request_guard_state(base_url: str, installed: Mapping[str, str]) -> None:
    """Called once per launch, when the ComfyUI StableNew started is ready."""

    warning = request_guard_warning(base_url, installed)
    if warning:
        logger.warning("%s", warning)
    else:
        logger.info("ComfyUI's request guard is active")


__all__ = ["GUARD_FILE", "GUARD_HEADER", "log_request_guard_state", "request_guard_warning"]
