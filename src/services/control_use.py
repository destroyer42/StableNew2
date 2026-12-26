"""CONTROL-USE-COUNT: how often each PC and phone control is used, kept in one small file on this PC.

Only a control's fixed name (its Help page id, or a phone hook written in the app's code) and a count per day. Never
what was typed, chosen or shown. The file is ``state/control_use.json``; days older than 90 are dropped, and a broken
file is replaced. A write that fails is dropped without a word: counting never slows or breaks anything.
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from src.help_wiki import get as help_entry
from src.state.workspace_paths import workspace_paths
from src.utils.atomic_io import atomic_write_text
from src.utils.control_names import Vocabulary, shaped, vocabulary

#: ``settings.json``: false turns the count off.
SETTING = "control_use_count"
KEPT_DAYS = 90
#: Batch keys of the phones' counts that are remembered, so a batch delivered twice is counted once.
BATCHES_KEPT = 200
PC, PHONE = "pc:", "phone:"
PHONE_STATIC = Path(__file__).resolve().parents[2] / "services/review_gateway/review_gateway/static"

Row = tuple[str, str, int]  # day, "pc:name" or "phone:name", count


@lru_cache(maxsize=1)
def phone_names() -> Vocabulary:
    return vocabulary(PHONE_STATIC)


def _counted_name(name: object) -> bool:
    if not isinstance(name, str):
        return False
    side, colon, rest = name.partition(":")
    return side + colon in (PC, PHONE) and shaped(rest)


def _is_day(text: object) -> bool:
    try:
        return isinstance(text, str) and date.fromisoformat(text).isoformat() == text
    except ValueError:
        return False


class ControlUseFile:
    def __init__(self, path: Path, today: Callable[[], date] = date.today) -> None:
        self.path, self._today = Path(path), today
        self._lock = threading.Lock()

    def read(self) -> tuple[dict[str, dict[str, int]], list[str]]:
        """``({day: {name: count}}, batch keys)``; a missing or broken file, or part, reads as nothing."""

        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            days, batches = data["days"], data["batches"]
            kept = {
                day: {
                    name: count
                    for name, count in names.items()
                    if _counted_name(name) and type(count) is int and count > 0
                }
                for day, names in days.items()
                if _is_day(day) and isinstance(names, dict)
            }
            return kept, [one for one in batches if isinstance(one, str)]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return {}, []

    def add(self, rows: Iterable[Row], batch: str = "") -> bool:
        """Add the counts and write. ``True`` when they are on disk, or this batch already was."""

        with self._lock:
            days, batches = self.read()
            if batch and batch in batches:
                return True
            oldest = (self._today() - timedelta(days=KEPT_DAYS - 1)).isoformat()
            for day, name, count in rows:
                if _is_day(day) and _counted_name(name) and type(count) is int and count > 0:
                    names = days.setdefault(day, {})
                    names[name] = names.get(name, 0) + count
            if batch:
                batches.append(batch)
            text = json.dumps(
                {
                    "days": {day: days[day] for day in sorted(days) if day >= oldest},
                    "batches": batches[-BATCHES_KEPT:],
                },
                separators=(",", ":"),
            )
            try:
                atomic_write_text(self.path, text)
            except OSError:
                return False
            return True


class ControlUse:
    """Clicks are gathered in memory and written later, off the thread that saw them."""

    def __init__(
        self, file: ControlUseFile, *, enabled: bool = True, today: Callable[[], date] = date.today
    ) -> None:
        self.file, self.enabled, self._today = file, enabled, today
        self._waiting: Counter[tuple[str, str]] = Counter()
        self._lock = threading.Lock()

    def record_pc(self, help_id: str) -> None:
        """One use of the PC control with this Help id; an id no Help page has is not kept."""

        if not self.enabled or help_entry(help_id) is None:
            return
        with self._lock:
            self._waiting[(self._today().isoformat(), PC + help_id)] += 1

    @property
    def waiting(self) -> bool:
        with self._lock:
            return bool(self._waiting)

    def flush(self) -> None:
        with self._lock:
            waiting, self._waiting = self._waiting, Counter()
        if waiting:
            self.file.add((day, name, count) for (day, name), count in waiting.items())

    def add_phone(self, batch: str, counts: Iterable[tuple[str, str, int]]) -> bool:
        """Store one batch from the gateway once; ``False`` when it must be asked for again."""

        if not self.enabled:
            return True  # taken and dropped, so it does not wait at the gateway
        names = phone_names()
        rows = []
        for day, name, count in counts:
            fixed = names.fixed(name)
            if fixed is not None:
                rows.append((day, PHONE + fixed, count))
        return self.file.add(rows, batch)


def default_file() -> ControlUseFile:
    return ControlUseFile(workspace_paths.state_dir(create=False) / "control_use.json")


@lru_cache(maxsize=1)
def shared() -> ControlUse:
    """The app's one counter, on unless ``settings.json`` says otherwise."""

    from src.utils.config import ConfigManager

    enabled = ConfigManager().load_settings().get(SETTING, True) is not False
    return ControlUse(default_file(), enabled=enabled)
