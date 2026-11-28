"""Where ``ConfigManager`` keeps the app's mutable settings, and the one-time move out of the checkout.

``settings.json``, ``last_settings.json`` and ``pack_overrides.json`` are per-user state. They used to live in the
repository's ``presets/``, where every save left uncommitted changes that blocked the live updater. ``ConfigManager``
is their only writer; the read-only helpers here exist for the few readers that must not build one.
"""

from __future__ import annotations

import json
import logging
import os
import platform
from collections.abc import Mapping
from pathlib import Path

from src.utils.atomic_io import atomic_publish_bytes

SETTINGS_DIR_ENV = "STABLENEW_SETTINGS_DIR"
SETTINGS_FILENAME = "settings.json"
LAST_SETTINGS_FILENAME = "last_settings.json"
PACK_OVERRIDES_FILENAME = "pack_overrides.json"
APP_SETTINGS_FILENAMES = (SETTINGS_FILENAME, LAST_SETTINGS_FILENAME, PACK_OVERRIDES_FILENAME)

logger = logging.getLogger(__name__)

#: Old files already reported as not movable: ``ConfigManager`` is built often, the reason is logged once.
_reported: set[str] = set()


def resolve_settings_dir(
    settings_dir: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    system_name: str | None = None,
    home_dir: str | Path | None = None,
) -> Path:
    """Return the per-user settings directory without creating it.

    Explicit dependency injection wins, followed by ``STABLENEW_SETTINGS_DIR``. The remaining locations follow the
    platform's normal per-user data convention, beside the PromptPacks (``%LOCALAPPDATA%\\StableNew\\Settings`` on
    Windows), and deliberately never a repository-relative directory.
    """

    if settings_dir is not None:
        return Path(settings_dir)

    environment = os.environ if environ is None else environ
    configured_dir = environment.get(SETTINGS_DIR_ENV)
    if configured_dir:
        return Path(configured_dir)

    resolved_system = system_name or platform.system()
    if resolved_system == "Windows":
        local_app_data = environment.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / "StableNew" / "Settings"
        home = Path(home_dir) if home_dir is not None else Path.home()
        return home / "AppData" / "Local" / "StableNew" / "Settings"

    data_home = environment.get("XDG_DATA_HOME")
    if data_home:
        return Path(data_home) / "StableNew" / "Settings"
    home = Path(home_dir) if home_dir is not None else Path.home()
    return home / ".local" / "share" / "StableNew" / "Settings"


def settings_file_to_read(
    legacy_dir: str | Path,
    name: str = SETTINGS_FILENAME,
    *,
    settings_dir: str | Path | None = None,
) -> Path:
    """The file that holds ``name`` now: the per-user one, else a not yet moved one in ``legacy_dir``.

    The old file is only read while the per-user one does not exist (not migrated yet, damaged, or the copy failed), so
    a stored choice is never silently replaced by a default. Nothing is created.
    """

    current = resolve_settings_dir(settings_dir) / name
    if current.exists():
        return current
    legacy = Path(legacy_dir) / name
    return legacy if legacy.is_file() else current


def migrate_legacy_settings(legacy_dir: str | Path, settings_dir: str | Path) -> None:
    """Copy each old file that has no per-user counterpart, once. The old file stays; nothing is overwritten.

    A damaged old file is not copied: it stays the file that is read, so it is reported exactly as before and can be
    repaired where it is. Never raises.
    """

    for name in APP_SETTINGS_FILENAMES:
        source = Path(legacy_dir) / name
        target = Path(settings_dir) / name
        if target.exists() or not source.is_file():
            continue
        try:
            _copy_verified(source, target)
        except FileExistsError:
            continue  # another process published it first; theirs stands
        except (OSError, ValueError, RecursionError) as exc:
            if str(source) not in _reported:
                _reported.add(str(source))
                logger.warning(
                    "Could not move %s to %s; still reading the old file: %s", source, target, exc
                )
            continue
        logger.info(
            "Moved %s out of the checkout: copied %s to %s (the old file was left in place)",
            name,
            source,
            target,
        )


def _copy_verified(source: Path, target: Path) -> None:
    data = source.read_bytes()
    if not isinstance(json.loads(data.decode("utf-8")), dict):
        raise ValueError(f"{source.name} is not a JSON object")
    atomic_publish_bytes(target, data)
    if target.read_bytes() != data:
        target.unlink()
        raise OSError(f"the copy of {source.name} did not read back identically")


__all__ = [
    "APP_SETTINGS_FILENAMES",
    "LAST_SETTINGS_FILENAME",
    "PACK_OVERRIDES_FILENAME",
    "SETTINGS_DIR_ENV",
    "SETTINGS_FILENAME",
    "migrate_legacy_settings",
    "resolve_settings_dir",
    "settings_file_to_read",
]
