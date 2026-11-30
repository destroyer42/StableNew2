"""StableNew - Stable Diffusion WebUI Automation Package"""

import logging
from pathlib import Path

#: ``.stableNew_version.txt`` at the repository root is the single version source (``pyproject.toml`` reads it too).
VERSION_FILE = Path(__file__).resolve().parents[1] / ".stableNew_version.txt"


def _read_version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8-sig").strip()
    except OSError as exc:
        logging.getLogger(__name__).warning("Version file %s is unreadable: %s", VERSION_FILE, exc)
        return "0+unknown"


__version__ = _read_version()
