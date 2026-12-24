"""The manifest's record of the extra modules (text encoders, VAE) Forge really had selected.

It is filled only from read-backs ``ForgeWebUIClient`` already makes, so it costs no request and can neither fail nor
delay a picture. It is evidence of what Forge reported, never of what was asked for, and nothing replays from it.
Any other client leaves the manifest without the field.
"""

from __future__ import annotations

from typing import Any

from src.api.forge_client import ForgeWebUIClient

#: ``{"status": "read", "files": [...]}`` (an empty list means Forge had no extra module) or ``{"status": "unknown"}``.
OBSERVED_MODULES_KEY = "forge_modules_observed"


def start_job_manifest_record(pipeline: Any, job_extra: dict[str, Any]) -> None:
    """Set the job's own manifest entries and drop an earlier job's module read-back."""

    pipeline._current_phone_settings = job_extra
    client = getattr(pipeline, "client", None)
    if isinstance(client, ForgeWebUIClient):
        client.observed_modules = None


def manifest_extras(pipeline: Any) -> dict[str, Any] | None:
    """What is merged over one stage manifest: the job's own entries, plus the Forge module read-back."""

    extra = getattr(pipeline, "_current_phone_settings", None)
    client = getattr(pipeline, "client", None)
    if not isinstance(client, ForgeWebUIClient):
        return extra
    files = client.observed_modules
    observed = {"status": "unknown"} if files is None else {"status": "read", "files": list(files)}
    return {**(extra or {}), OBSERVED_MODULES_KEY: observed}
