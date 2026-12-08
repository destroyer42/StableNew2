"""Source-path rules: absolute local files under an allowed root, with links resolved before the root check.

The order matters. A path is judged as text first, so a UNC or device path is never opened (opening ``\\\\host\\share``
would send the user's Windows credentials to that host). Then it must name something under a root, and only then is the
filesystem read, one link at a time, with each link's target judged as text before it is followed.
"""

from __future__ import annotations

import os
import re
import stat
import sys
from collections.abc import Iterable
from pathlib import Path

from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.schema import MAX_PATH

_MAX_LINK_HOPS = 32
_DRIVE_REMOTE = 4
_FORBIDDEN_CHARS = frozenset('<>"|?*')
_DRIVE_PATH = re.compile(r"[A-Za-z]:\\")
_EXTENDED_DRIVE = re.compile(r"\\\\\?\\(?=[A-Za-z]:\\)")
#: Windows opens these names as devices in any folder, with or without an extension.
DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{stem}{digit}" for stem in ("com", "lpt") for digit in "0123456789¹²³"}
)


def is_device_name(component: str) -> bool:
    return component.split(".", 1)[0].rstrip(" ").casefold() in DEVICE_NAMES


def _refused(detail: str) -> BatchRejected:
    return BatchRejected(RejectReason.SOURCE_PATH_REFUSED, detail)


def _is_remote_drive(path: str) -> bool:
    """A drive letter mapped to a network share."""

    if sys.platform != "win32":  # spelled so that a Linux type check skips ``windll``
        return False
    import ctypes

    return bool(ctypes.windll.kernel32.GetDriveTypeW(f"{path[:2]}\\") == _DRIVE_REMOTE)


def check_path_text(text: str) -> None:
    """Refuse by spelling alone: relative, UNC, device, stream and traversal forms. Touches no file."""

    if not text or len(text) > MAX_PATH:
        raise _refused("a path must be 1 to 1024 characters")
    if any(not char.isprintable() or char in _FORBIDDEN_CHARS for char in text):
        raise _refused("a path has a character that is not allowed")
    spelled = text.replace("/", "\\")
    if spelled.startswith("\\\\"):
        raise _refused("UNC and device paths are refused")
    if os.name == "nt":
        if not _DRIVE_PATH.match(spelled):
            raise _refused("a path must be absolute, with a drive letter")
        parts = spelled[3:].split("\\")
    else:
        if not text.startswith("/"):
            raise _refused("a path must be absolute")
        parts = spelled[1:].split("\\")
    for part in parts:
        if ":" in part:
            raise _refused("alternate data streams are refused")
        if part in {".", ".."} or part.endswith((".", " ")):
            raise _refused("a path component may not be '.', '..' or end in a dot or space")
        if is_device_name(part):
            raise _refused("device names are refused")


def _follow_links(path: Path) -> Path:
    """The real path, following one link at a time and judging each target before it is opened."""

    pending = list(path.parts[1:])
    current = Path(path.parts[0])
    hops = 0
    while pending:
        current = current / pending.pop(0)
        if not (os.path.islink(current) or os.path.isjunction(current)):
            continue
        hops += 1
        if hops > _MAX_LINK_HOPS:
            raise _refused("too many links in one path")
        target = _EXTENDED_DRIVE.sub("", os.readlink(current), count=1)
        if not target.replace("/", "\\").startswith("\\\\") and not os.path.isabs(target):
            target = os.path.normpath(os.path.join(current.parent, target))
        check_path_text(target)
        if _is_remote_drive(target):
            raise _refused("a link leads to a network drive")
        resolved = Path(target)
        pending = list(resolved.parts[1:]) + pending
        current = Path(resolved.parts[0])
    return Path(os.path.realpath(current))


def _usable_roots(roots: Iterable[str | os.PathLike[str]]) -> list[tuple[Path, Path]]:
    """``(as configured, resolved)`` for each root that is itself an allowed local path; the others allow nothing."""

    usable: list[tuple[Path, Path]] = []
    for root in roots:
        text = os.fspath(root)
        try:
            check_path_text(text)
            if not _is_remote_drive(text):
                usable.append((Path(text), _follow_links(Path(text))))
        except (BatchRejected, OSError):
            continue
    return usable


def resolve_source_path(text: str, roots: Iterable[str | os.PathLike[str]]) -> Path:
    """The resolved path of a readable regular file under one of ``roots``, or ``BatchRejected``."""

    check_path_text(text)
    if _is_remote_drive(text):
        raise _refused("network drives are refused")
    candidate = Path(text)
    usable = _usable_roots(roots)
    outside = BatchRejected(
        RejectReason.SOURCE_OUTSIDE_ROOTS, "a path is not under an allowed root"
    )
    if not any(candidate.is_relative_to(a) or candidate.is_relative_to(b) for a, b in usable):
        raise outside
    unreadable = BatchRejected(
        RejectReason.SOURCE_UNREADABLE, f"cannot read {candidate.name or 'the source'}"
    )
    try:
        resolved = _follow_links(candidate)
        if not any(resolved.is_relative_to(real) for _, real in usable):
            raise outside
        if not stat.S_ISREG(resolved.stat().st_mode):
            raise unreadable
        with resolved.open("rb") as stream:
            stream.read(1)
    except OSError as exc:
        raise unreadable from exc
    return resolved
