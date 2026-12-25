"""PC-LEARNED-PARSE: the parsed rows of a learning evidence file, kept in memory once and shared by all its readers.

The file is append-only but for the review-feedback undo and the site's receipts, which replace it. So when it only
grew, only the new lines are parsed; when it shrank, was replaced or its known bytes changed, it is read whole again.

The rows are read-only: changing one raises ``TypeError``, so no reader can change what another sees. They are ``dict``
and ``list`` to every check and to ``json``, and any copy of them (``dict(row)``, ``copy``, ``pickle``) can be changed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from time import perf_counter
from typing import Any, BinaryIO, NoReturn

from src.utils import part_times

logger = logging.getLogger(__name__)

#: What the kept rows of all files may cost together (an estimate; 63 MB of records take about 150 MB).
#: Above it the longest unused file is let go.
KEEP_LIMIT_BYTES = 300 * 1024 * 1024
#: Bytes compared at the start of the file and just before the first unread one, to tell a longer file from another one.
_PROOF_BYTES = 64 * 1024
#: Texts up to this length (keys, names, settings) repeat from row to row and are kept once.
_SHARED_TEXT = 48


def _refuse(*_args: Any, **_kwargs: Any) -> NoReturn:
    raise TypeError("a shared learning record is read-only; copy it first")


class ReadOnlyDict(dict[str, Any]):
    __slots__ = ()
    __setitem__ = __delitem__ = __ior__ = _refuse
    update = setdefault = pop = popitem = clear = _refuse

    def __reduce_ex__(self, _protocol: Any) -> Any:
        return dict, (dict(self),)


class ReadOnlyList(list[Any]):
    __slots__ = ()
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _refuse
    append = extend = insert = pop = remove = _refuse
    clear = sort = reverse = _refuse

    def __reduce_ex__(self, _protocol: Any) -> Any:
        return list, (list(self),)


_NO_DICT = ReadOnlyDict()
_NO_LIST = ReadOnlyList()


@dataclass(frozen=True, slots=True)
class _Mark:
    """Up to where the file was read, and how to know it again."""

    inode: int
    size: int
    mtime_ns: int
    #: The end of the last whole line. What follows (a line still being written) is read again next time.
    offset: int
    proof: str
    #: How many lines, rows and damaged lines lie before ``offset``.
    lines: int
    rows: int
    damaged: int
    undecodable: tuple[Any, ...] | None
    cost: int


@dataclass(frozen=True, slots=True)
class RecordFile:
    """One state of the file. It never changes; a later read gives another one."""

    #: Every line that parses, in file order (a line may hold something else than an object).
    rows: tuple[Any, ...]
    #: ``(line number, why)`` of each line that does not parse.
    damaged: tuple[tuple[int, str], ...]
    #: The first bytes that are not UTF-8. The rows were read with replacement characters.
    undecodable: tuple[Any, ...] | None
    #: About how many bytes of memory the rows take.
    cost: int
    mark: _Mark

    def check_text(self) -> None:
        """Raises ``UnicodeDecodeError`` as a strict read of the file would."""

        if self.undecodable is not None:
            raise UnicodeDecodeError(*self.undecodable)


class _Parser:
    """Parses lines to read-only rows and adds up what they cost."""

    def __init__(self) -> None:
        self.cost = 0
        self.rows: list[Any] = []
        self.damaged: list[tuple[int, str]] = []
        self.undecodable: tuple[Any, ...] | None = None
        self._decode = json.JSONDecoder(object_pairs_hook=self._object).decode

    def _value(self, value: Any) -> Any:
        kind = type(value)
        if kind is str:
            if len(value) <= _SHARED_TEXT:
                return sys.intern(value)
            self.cost += sys.getsizeof(value)
        elif kind is list:
            if not value:
                return _NO_LIST
            value = ReadOnlyList([self._value(item) for item in value])
            self.cost += sys.getsizeof(value)
        elif kind is float or kind is int:
            self.cost += 28
        return value

    def _object(self, pairs: list[tuple[str, Any]]) -> ReadOnlyDict:
        if not pairs:
            return _NO_DICT
        found = ReadOnlyDict({sys.intern(key): self._value(value) for key, value in pairs})
        self.cost += sys.getsizeof(found)
        return found

    def line(self, number: int, raw: bytes) -> None:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            if self.undecodable is None:
                self.undecodable = error.args
            text = raw.decode("utf-8", errors="replace")
        text = text.strip()
        if not text:
            return
        try:
            self.rows.append(self._value(self._decode(text)))
        # RecursionError: absurdly nested input raises it, not ``ValueError``.
        except (ValueError, RecursionError) as error:
            self.damaged.append((number, str(error)))


def _proof(stream: BinaryIO, offset: int) -> str:
    """What the known bytes look like: the first ones and those just before ``offset``."""

    found = hashlib.sha256()
    for start in (0, max(0, offset - _PROOF_BYTES)):
        stream.seek(start)
        found.update(stream.read(min(_PROOF_BYTES, offset - start)))
    return found.hexdigest()


def _is_longer(stream: BinaryIO, stat: os.stat_result, before: _Mark) -> bool:
    return (
        before.inode == stat.st_ino
        and stat.st_size > before.size
        and _proof(stream, before.offset) == before.proof
    )


def _read(path: str, before: RecordFile | None) -> RecordFile:
    # The file is closed before the parsing: on Windows an open file cannot be replaced by its writer.
    with open(path, "rb") as stream:
        stat = os.fstat(stream.fileno())
        if before is not None:
            mark = before.mark
            if (mark.inode, mark.size, mark.mtime_ns) == (
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
            ):
                return before
            if not _is_longer(stream, stat, mark):
                before = None
        start = before.mark.offset if before else 0
        stream.seek(start)
        data = stream.read(stat.st_size - start)
        whole = data.rfind(b"\n") + 1
        proof = _proof(stream, start + whole)

    began = perf_counter()
    parser = _Parser()
    lines = 0
    if before is not None:
        lines = before.mark.lines
        parser.cost = before.mark.cost
        parser.undecodable = before.mark.undecodable
    first = 0
    while first < whole:
        end = data.index(b"\n", first)
        lines += 1
        parser.line(lines, data[first:end])
        first = end + 1
    rows: tuple[Any, ...] = tuple(parser.rows)
    damaged = tuple(parser.damaged)
    if before is not None:
        rows = before.rows[: before.mark.rows] + rows
        damaged = before.damaged[: before.mark.damaged] + damaged
    mark = _Mark(
        stat.st_ino,
        stat.st_size,
        stat.st_mtime_ns,
        start + whole,
        proof,
        lines,
        len(rows),
        len(damaged),
        parser.undecodable,
        parser.cost,
    )
    if whole < len(data):
        # The last line has no end yet. It counts now if it parses, as in a whole read, and is read again next time.
        parser.rows, parser.damaged = [], []
        parser.line(lines + 1, data[whole:])
        rows += tuple(parser.rows)
        damaged += tuple(parser.damaged)
    part_times.add("records", perf_counter() - began)
    return RecordFile(rows, damaged, parser.undecodable, parser.cost, mark)


class RecordStore:
    """The kept files. Two threads that ask for one file at once share one read."""

    def __init__(self, limit: int = KEEP_LIMIT_BYTES) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self._reading: dict[str, threading.Lock] = {}
        #: Longest unused first.
        self._kept: dict[str, RecordFile] = {}
        self._warned = False

    def read(self, path: str | os.PathLike[str]) -> RecordFile:
        """The file as it is now. Raises ``OSError`` when it is missing or cannot be read."""

        key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            reading = self._reading.setdefault(key, threading.Lock())
        with reading:
            with self._lock:
                before = self._kept.get(key)
            try:
                found = _read(os.fspath(path), before)
            except OSError:
                with self._lock:
                    self._kept.pop(key, None)
                raise
            with self._lock:
                self._kept.pop(key, None)
                self._kept[key] = found
                self._let_go()
        return found

    def _let_go(self) -> None:
        total = sum(file.cost for file in self._kept.values())
        while self._kept and total > self._limit:
            total -= self._kept.pop(next(iter(self._kept))).cost
            if not self._kept and not self._warned:
                self._warned = True
                logger.warning(
                    "The learning records take more than %d MB in memory and are not kept: every reader reads them again",
                    self._limit // (1024 * 1024),
                )


_STORE = RecordStore()


def read_records(path: str | os.PathLike[str]) -> RecordFile:
    """The parsed rows of ``path`` as it is now, from the app's one store."""

    return _STORE.read(path)


def rows_of_kind(
    path: str | os.PathLike[str], kinds: Collection[str]
) -> Iterator[Mapping[str, Any]]:
    """The rows whose ``metadata`` names one of ``kinds``, in file order; damaged lines are skipped."""

    for row in read_records(path).rows:
        metadata = row.get("metadata") if isinstance(row, dict) else None
        if isinstance(metadata, dict):
            kind = metadata.get("record_kind")
            if isinstance(kind, str) and kind in kinds:
                yield row


__all__ = ["KEEP_LIMIT_BYTES", "RecordFile", "RecordStore", "read_records", "rows_of_kind"]
