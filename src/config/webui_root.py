"""One lookup for the WebUI folder: argument, then STABLENEW_WEBUI_ROOT, then the configured root."""

from __future__ import annotations

import os
from pathlib import Path


def resolve_webui_root(webui_root: Path | str | None = None) -> Path | None:
    """Return the WebUI folder, or ``None`` when nothing at all is configured."""

    configured = webui_root or os.environ.get("STABLENEW_WEBUI_ROOT", "")
    if not configured:
        from src.config.app_config import STABLENEW_WEBUI_ROOT

        configured = STABLENEW_WEBUI_ROOT
    return Path(configured).expanduser() if configured else None
