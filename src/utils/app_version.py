"""The full product version: ``MAJOR.MINOR`` from ``.stableNew_version.txt`` plus a patch number from git.

The patch is the commit count since the version file last changed.  An install without git (a zip or a copied folder)
uses the stamp ``tools/make_snapshot.ps1`` writes, and without one reports ``MAJOR.MINOR.0+unknown``.
"""

from __future__ import annotations

import functools
import logging
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION_FILE_NAME = ".stableNew_version.txt"
STAMP_FILE_NAME = ".stableNew_build_version.txt"

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _read_line(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        return ""


def _git(root: Path, *args: str) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""
    return done.stdout.strip()


def resolve_version(root: Path = ROOT) -> str:
    """The version of the install at ``root``; never raises."""

    base = _read_line(root / VERSION_FILE_NAME)
    if not base:
        logging.getLogger(__name__).warning("Version file in %s is unreadable", root)
        return "0+unknown"
    changed = _git(root, "log", "-1", "--format=%H", "--", VERSION_FILE_NAME)
    if changed:
        count = _git(root, "rev-list", "--count", f"{changed}..HEAD")
        if count.isdigit():
            return f"{base}.{count}"
    stamp = _read_line(root / STAMP_FILE_NAME)
    # A stamp left over from another MAJOR.MINOR is stale.
    return stamp if stamp.startswith(f"{base}.") else f"{base}.0+unknown"


@functools.lru_cache(maxsize=1)
def app_version() -> str:
    """This process's version, resolved once."""

    return resolve_version()


__all__ = ["STAMP_FILE_NAME", "VERSION_FILE_NAME", "app_version", "resolve_version"]
