"""BACKEND-STATUS-PHONE: the ``backend_status`` catalog section, the Forge and ComfyUI state the PC's status bar shows.

The state is read from the status reader the desktop already has (``BackendStatusSource``, set on the application
controller beside the status bar): nothing is probed, started or contacted here. Only the status word crosses, without
the loaded model's name, and never the hover detail, which may name files.

``seen_at`` is when an engine that is not running was last known to run: when this section last read it running, and
for Forge also when it last answered with the model list the PC saved. ``saved_model_list`` is there while the model
lists the phone offers are not from a running Forge; its ``seen_at`` is when Forge last answered with them.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

from src.app.phone_control.plan import ControlContext, Section, SectionSource
from src.utils import review_gateway_flags as gateway_flags

log = logging.getLogger(__name__)

FEATURE: Final = gateway_flags.BACKEND_STATUS
SECTION: Final = "backend_status"
#: The colour the desktop gives an engine that is running.
_RUNNING: Final = "green"
_NAMED: Final = re.compile(r"\s*\([^)]*\)")


def _utc(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class BackendSection:
    """Builds the section, remembering when each engine was last read running."""

    def __init__(self, app: Any, clock: Callable[[], float] = time.time) -> None:
        self._app = app
        self._clock = clock
        self._running: dict[str, float] = {}

    def sections(self) -> tuple[Section, ...]:
        source = getattr(self._app, "backend_status_source", None)
        if source is None:
            return ()
        try:
            forge, comfy = source.collect()
        except (AttributeError, TypeError, ValueError, KeyError, RuntimeError, OSError) as error:
            # A busy or closing app is read again next time.
            log.debug("The engine states were not read for the phone (%s)", type(error).__name__)
            return ()
        service = getattr(self._app, "resource_service", None)
        from_saved = getattr(service, "models_from_saved_copy", False) is True
        stamp = self._saved_stamp(service)
        now = self._clock()
        engines = [
            self._engine("forge", forge, now, stamp),
            self._engine("comfy", comfy, now, None),
        ]
        body: dict[str, Any] = {"engines": engines}
        if from_saved or forge.color != _RUNNING:
            # A list read live before Forge stopped is as old as the last time it ran; a saved copy is older.
            ran = None if from_saved else self._running.get("forge")
            seen = max((at for at in (stamp, ran) if at is not None), default=None)
            body["saved_model_list"] = {} if seen is None else {"seen_at": _utc(seen)}
        return (Section(SECTION, body),)

    def _engine(self, key: str, status: Any, now: float, stamp: float | None) -> dict[str, Any]:
        name, _, state = str(status.text).partition(": ")
        entry: dict[str, Any] = {
            "id": key,
            "name": name[:40] or key,
            "state": _NAMED.sub("", state)[:60] or "unknown",
            "problem": bool(status.is_error),
        }
        if status.color == _RUNNING:
            self._running[key] = now
            return entry
        seen = max((at for at in (stamp, self._running.get(key)) if at is not None), default=None)
        if seen is not None:
            entry["seen_at"] = _utc(seen)
        return entry

    @staticmethod
    def _saved_stamp(service: Any) -> float | None:
        read = getattr(getattr(service, "saved_lists", None), "seen_at", None)
        return read("models") if callable(read) else None


def section_sources(context: ControlContext) -> tuple[SectionSource, ...]:
    return (SectionSource(BackendSection(context.app).sections, feature=FEATURE),)
