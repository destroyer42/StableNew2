"""Wait for the face/hand add-on's address before the job that needs it (FORGE-ADETAILER-ROUTE-LATE).

Forge reports ready a few seconds before its extensions register their routes, so a job that begins with a face or
hand pass could be answered 404. Read-only GETs on the client's session; nothing is sent to Forge to run.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import requests

#: About 6 s has been seen; the bound leaves room for a slower start.
WAIT_SECONDS = 30.0
POLL_SECONDS = 1.0
_PATH = "/stablenew/v1/adetailer/localized/version"


def wait_for_localized_route(client: Any, check_cancelled: Callable[[], None]) -> str | None:
    """``None`` when the job may be sent, else why the address never appeared.

    Only a 404 waits: any other answer, or none at all, is left for the job's own request to report.
    """

    session = getattr(client, "_session", None)
    if session is None:
        return None
    url = f"{client.base_url}{_PATH}"
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            response = session.get(url, timeout=5.0)
        except requests.RequestException:
            return None
        status = response.status_code
        response.close()
        if status != 404:
            return None
        if time.monotonic() >= deadline:
            return (
                f"Forge's face and hand add-on did not appear within {WAIT_SECONDS:.0f} seconds, so no face or "
                "hand job was sent. Run scripts/bootstrap_managed_forge_windows.ps1 with -SyncOwnedExtensions, "
                "then restart Forge."
            )
        check_cancelled()
        time.sleep(POLL_SECONDS)


__all__ = ["wait_for_localized_route"]
