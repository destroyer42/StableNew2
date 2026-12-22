"""The append-only logs of a run folder (``state.jsonl``, ``results.jsonl``) and its JSON files, read strictly.

A crash during an append leaves a torn last line without a newline: it is ignored, and the next append closes it on its
own line and marks it, so it never swallows the new record.  Any other line that cannot be read is damage: the file is
left exactly as it is and the command stops, because a lost line could mean a cell that is run twice.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

#: The key of the record that follows a closed torn line; its value is that line's number.
TORN_KEY = "torn_line"


class DamagedFileError(ValueError):
    """A run-folder file that cannot be trusted; it was not changed."""


def _damaged(path: Path, detail: str) -> DamagedFileError:
    return DamagedFileError(
        f"{path} is damaged ({detail}); it was left as it is: repair or move it first"
    )


def _parse(raw: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(raw.decode("utf-8"))
    except ValueError:  # includes UnicodeDecodeError
        return None
    return value if isinstance(value, dict) else None


def read_lines(
    path: Path, valid: Callable[[Mapping[str, Any]], bool] = lambda record: True
) -> list[dict[str, Any]]:
    """Every record of the log.  Raises ``DamagedFileError`` for anything but a torn last line."""

    path = Path(path)
    if not path.is_file():
        return []
    parts = path.read_bytes().split(b"\n")
    tail = (
        parts.pop()
    )  # empty when the file ends with a newline, as every finished append leaves it
    records: list[dict[str, Any]] = []
    torn = 0
    for number, raw in enumerate(parts, start=1):
        value = _parse(raw)
        if torn:
            if value != {TORN_KEY: torn}:
                break
            torn = 0
        elif value is None:
            torn = number  # fine only when the next line says so
        elif not valid(value):
            raise _damaged(path, f"line {number} is not a record of this file")
        else:
            records.append(value)
    if torn:
        raise _damaged(path, f"line {torn} cannot be read")
    last = _parse(tail)
    if last is not None:
        if not valid(last):
            raise _damaged(path, "the last line is not a record of this file")
        records.append(last)
    return records


def append_line(path: Path, record: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = path.read_bytes() if path.is_file() else b""
    lead = ""
    if data and not data.endswith(b"\n"):
        lead = "\n"
        if _parse(data.rsplit(b"\n", 1)[-1]) is None:
            lead += json.dumps({TORN_KEY: data.count(b"\n") + 1}) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(lead + json.dumps(record, sort_keys=True, default=str) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_json(path: Path, kind: type) -> Any:
    """A JSON file of the run folder that must hold a ``kind`` (dict or list)."""

    path = Path(path)
    try:
        value = json.loads(path.read_bytes().decode("utf-8"))
    except ValueError as exc:
        raise _damaged(path, "not readable JSON") from exc
    if not isinstance(value, kind):
        raise _damaged(path, "not the expected content")
    return value


def write_json(path: Path, value: Any) -> None:
    """Whole file or nothing: written beside the target, then renamed over it."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    os.replace(temporary, path)
