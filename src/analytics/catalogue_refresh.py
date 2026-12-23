"""Export the model catalogue again when its source folder is newer than the app's copy.

The source folder is the ``analytics_catalogue_source`` setting, unset by default. Call ``refresh_if_stale`` from a
worker only: it reads files and may run the exporter. The new file is written beside the copy, checked, and only
then moved over it, so a failed or empty export keeps the old one.
"""

from __future__ import annotations

import importlib
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path

from src.analytics import model_catalogue as mc

logger = logging.getLogger(__name__)

SOURCE_SETTING = "analytics_catalogue_source"
FAILED_NOTE = "Could not refresh from the source folder ({why}); showing the older copy."

_lock = threading.Lock()
#: Copy path -> (source, its newest mtime, note) of a failed export, so an unchanged source is not retried.
_failed: dict[str, tuple[str, int, str]] = {}


def configured_source() -> str:
    from src.utils.config import ConfigManager

    return str(ConfigManager().get_setting(SOURCE_SETTING, "") or "").strip()


def forget_failures() -> None:
    _failed.clear()


def _export(source: Path, out: Path) -> None:
    # Imported on use: the exporter is a command-line tool that the app needs only when a source is set.
    importlib.import_module("tools.model_catalogue.export").export(source, out)


def _newest_mtime(source: Path) -> int:
    """The newest change among the files the exporter reads; raises ``OSError`` when the folder is unreadable."""

    data = source / "data"
    files = list((data if data.is_dir() else source).glob("*.json"))
    analysis = source / "analysis.md"
    if analysis.is_file():
        files.append(analysis)
    if not files:
        raise OSError("no source files")
    return max(path.stat().st_mtime_ns for path in files)


def refresh_if_stale(
    out: Path,
    *,
    source: str | os.PathLike[str] | None = None,
    export: Callable[[Path, Path], object] | None = None,
) -> str:
    """Bring ``out`` up to date. Returns ``""``, or a short note (never a path) saying why it could not."""

    folder = str(configured_source() if source is None else source)
    if not folder:
        return ""
    out = Path(out)
    with _lock:
        try:
            newest = _newest_mtime(Path(folder))
        except OSError:
            return FAILED_NOTE.format(why="it is missing or empty")
        try:
            if out.stat().st_mtime_ns >= newest:
                return ""
        except FileNotFoundError:
            pass
        except OSError:
            return FAILED_NOTE.format(why="the copy cannot be read")
        key = str(out)
        known = _failed.get(key)
        if known is not None and known[:2] == (folder, newest):
            return known[2]
        note = _replace(Path(folder), out, export or _export)
        if note:
            _failed[key] = (folder, newest, note)
        else:
            _failed.pop(key, None)
        return note


def _replace(source: Path, out: Path, export: Callable[[Path, Path], object]) -> str:
    fresh = out.with_name(out.name + ".new")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        export(source, fresh)
        result = mc.load_catalogue(fresh)
        if result.doc is None or mc.validate_catalogue(result.doc):
            return FAILED_NOTE.format(why="the export broke its own format")
        if not result.doc["models"]:
            return FAILED_NOTE.format(why="the export was empty")
        os.replace(fresh, out)
        return ""
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        ImportError,
        SystemExit,
    ) as exc:  # every way the exporter refuses or trips on its source keeps the old copy
        logger.warning("Model catalogue refresh failed: %s", type(exc).__name__)
        return FAILED_NOTE.format(why=type(exc).__name__)
    finally:
        try:
            fresh.unlink(missing_ok=True)
        except OSError:
            logger.debug("Could not remove the temporary catalogue file", exc_info=True)
