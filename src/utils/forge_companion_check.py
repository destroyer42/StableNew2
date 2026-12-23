"""Warn when the installed StableNew face-repair add-on is older than the copy this app ships (FORGE-COMPANION-WARN).

The add-on is copied into the managed Forge by the bootstrap, so an app update alone leaves the old copy running.
This only reads the two files; it installs nothing.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from src.utils.managed_forge_runtime import (
    DEFAULT_MANIFEST,
    ManagedForgeUnavailable,
    load_manifest,
    managed_install_dir,
)

logger = logging.getLogger(__name__)

_NAME = "stablenew-adetailer-local"
_VERSION = re.compile(r'^COMPANION_VERSION\s*=\s*"(\d+(?:\.\d+)*)"', re.MULTILINE)
_REMEDY = "Close Forge and run scripts/bootstrap_managed_forge_windows.ps1 to update it."


def _version(text: str) -> tuple[int, ...] | None:
    match = _VERSION.search(text)
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def stale_companion_warning(
    install_dir: Path | None = None, manifest_path: Path = DEFAULT_MANIFEST
) -> str | None:
    """The warning to show, or ``None`` when the installed copy is current, newer, absent or unreadable."""

    try:
        manifest = load_manifest(manifest_path)
        owned = manifest["extensions"]["stablenew_owned"][_NAME]
        installed_root = (
            Path(install_dir) if install_dir else managed_install_dir(manifest)
        ) / str(manifest["runtime_dirs"]["extensions"])
        shipped_root = Path(manifest_path).resolve().parent.parent / str(owned["source"])
        for relative in owned["files"]:
            installed_path = installed_root / _NAME / relative
            if not installed_path.is_file():
                continue  # no add-on installed here: the runtime verifier's business
            installed = installed_path.read_text(encoding="utf-8").replace("\r\n", "\n")
            shipped = (shipped_root / relative).read_text(encoding="utf-8").replace("\r\n", "\n")
            if installed == shipped:
                continue
            old, new = _version(installed), _version(shipped)
            if old is not None and new is not None and old > new:
                continue
            found = ".".join(map(str, old)) if old else "unknown"
            wanted = ".".join(map(str, new)) if new else "unknown"
            return (
                f"Forge face-repair add-on is out of date (installed {found}, StableNew ships {wanted}). "
                f"{_REMEDY}"
            )
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        ManagedForgeUnavailable,
    ):  # never disturbs startup
        logger.debug("Face-repair add-on check skipped", exc_info=True)
    return None
