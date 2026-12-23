"""Check that the running Forge refuses requests from other sites (FORGE-REQUEST-GUARD).

The guard lives in the StableNew-owned Forge extension (``scripts/stablenew_request_guard.py``). This asks Forge for a
harmless read-only route the way another site would and expects the guard's own refusal; it changes nothing.
"""

from __future__ import annotations

import logging
from typing import Any

import requests

from src.api.webui_runtime_identity import effective_webui_base_url

logger = logging.getLogger(__name__)

GUARD_HEADER = "X-StableNew-Request-Guard"
_PROBE_PATH = "/stablenew/v1/adetailer/localized/version"
_TIMEOUT_SECONDS = 10.0
NOT_ACTIVE = (
    "Forge's request guard is not active, so Forge does not check who sends it requests. Close Forge and run "
    "scripts/bootstrap_managed_forge_windows.ps1 with -SyncOwnedExtensions, then start Forge again."
)
NOT_CONFIRMED = "StableNew could not confirm that Forge's request guard is active. Restart Forge to check again."


def request_guard_warning(base_url: str | None = None) -> str | None:
    """The warning to show, or ``None`` only when the guard itself refused the probe."""

    try:
        url = (base_url or effective_webui_base_url()).rstrip("/") + _PROBE_PATH
        response = requests.get(
            url,
            headers={"Sec-Fetch-Site": "cross-site"},
            timeout=_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
    except requests.RequestException:  # an unanswered check is reported, never taken as a pass
        logger.debug("Forge request guard check failed", exc_info=True)
        return NOT_CONFIRMED
    if response.status_code == 403 and response.headers.get(GUARD_HEADER):
        return None
    return NOT_ACTIVE


def submit_request_guard_check(app: Any) -> None:
    """On each READY: probe off the UI thread, then show a warning in the log and the status line."""

    def show(warning: str | None) -> None:  # delivered on the UI thread
        if warning:
            app._append_log(f"[webui] WARNING: {warning}")
            app._update_status(warning)

    app._background_tasks.submit(
        "webui:request-guard",
        request_guard_warning,
        on_result=show,
        on_error=lambda _exc: show(NOT_CONFIRMED),
    )


__all__ = ["request_guard_warning", "submit_request_guard_check"]
