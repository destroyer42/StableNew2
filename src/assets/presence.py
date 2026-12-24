"""A registry row outlives its file. A row whose file is gone says nothing about a file that is present."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")


def is_gone(path: Path) -> bool:
    """True only when the file is known to be absent; an unreadable path still counts as present."""

    try:
        Path(path).stat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def prefer_present(items: Iterable[T], paths_of: Callable[[T], Iterable[Path]]) -> list[T]:
    """The items that still have a file; all of them when none has, so old evidence is not lost with its file.

    One item needs no choice and costs no file access.
    """

    found = list(items)
    if len(found) < 2:
        return found
    present = [item for item in found if any(not is_gone(path) for path in paths_of(item))]
    return present or found


def records_with_present_file(
    records: Iterable[Any], kind: Any, matches: Callable[[Path], bool]
) -> list[Any]:
    """The registry records with a matching location of this kind; rows of gone files only when no other is left."""

    named = []
    for record in records:
        paths = [item.path for item in record.locations if item.kind is kind and matches(item.path)]
        if paths:
            named.append((record, paths))
    return [record for record, _paths in prefer_present(named, lambda item: item[1])]
