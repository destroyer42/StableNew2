"""NIGHTLY-RUN-PHONE: the ``nightly_check`` section and control: the check's line, its switch and the names it uses.

The words and the choices are the PC's own. The phone sends an id from the section, never a name or a file.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from src.app.nightly_check.compose import check_of, set_enabled
from src.app.nightly_check.names import AUTOMATIC
from src.app.nightly_check.service import NightlyCheck
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.review_gateway_protocol import ControlRequest
from src.utils import review_gateway_flags as gateway_flags

CONTROL: Final = "nightly_check"
SECTION: Final = "nightly_check"
FEATURE: Final = gateway_flags.NIGHTLY_CHECK
ACTS: Final = ("on", "off", "name")
BUILD_SECONDS: Final = 60.0
_MAX_CHOICES: Final = 500
#: Where a full path starts in an error's words: a drive, a share or a root folder.
_PATH = re.compile(r"(?:(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\|(?<![\w.<>-])/(?=[\w.-]+/)).*")


def key_of(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


def without_paths(text: str) -> str:
    return _PATH.sub("(a file on the PC)", text)


def body_of(check: NightlyCheck) -> tuple[dict[str, Any], bool]:
    """``({on, line, failed, names}, truncated)``."""

    line, failed = check.line()
    truncated = False
    names = []
    for row in check.names.rows() if check.names is not None else ():
        choices = [
            {"id": key_of(value), "name": shown[:120]} for value, shown in row.choices if shown
        ]
        chosen = key_of(row.chosen) if row.chosen else ""
        kept = choices[:_MAX_CHOICES]
        kept += [one for one in choices[_MAX_CHOICES:] if one["id"] == chosen]
        truncated = truncated or len(kept) < len(choices)
        names.append(
            {
                "key": row.key,
                "label": row.label,
                "chosen": chosen,
                # What is stored but not installed, so that the screen can say which.
                "missing": without_paths(row.chosen)[:120] if row.missing else "",
                "choices": kept,
            }
        )
    body = {
        "on": bool(check.enabled()),
        "line": line[:200],
        "failed": [without_paths(item)[:300] for item in failed[:8]],
        "automatic": AUTOMATIC,
        "names": names,
    }
    return body, truncated


class NightlyCheckHandler(ControlHandler):
    """``act`` is on, off or name; ``name`` and ``choice`` come with name only (an empty choice: automatic)."""

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        seen: list[Any] = [None]

        def mark(check: NightlyCheck) -> tuple[Any, ...]:
            return (check.enabled(), check.changed_at())

        def build() -> tuple[Section, ...]:
            check = check_of(context.app)
            if check is None:
                return ()
            seen[0] = mark(check)
            return (Section(SECTION, *body_of(check)),)

        def due() -> bool:
            check = check_of(context.app)
            return check is not None and mark(check) != seen[0]

        return (SectionSource(build, BUILD_SECONDS, due=due, feature=FEATURE),)

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if request.settings or request.recipe is not None:
            raise ActionRefused("setting_unknown")
        check = check_of(context.app)
        if check is None:
            raise ActionRefused("control_unavailable")
        act, name, choice = (
            str(request.params.get(key) or "") for key in ("act", "name", "choice")
        )
        if act not in ACTS:
            raise ActionRefused("setting_invalid")
        if act == "name":
            lines, apply = self._name(check, name, choice)
        else:
            lines, apply = self._switch(context.app, act == "on")
        return CompiledAction(
            (),
            lines,
            (),
            (CONTROL, act, name, choice),
            reprocess=False,
            kind="followup",
            title="Nightly check",
            apply=apply,
        )

    def _switch(
        self, app: Any, on: bool
    ) -> tuple[tuple[str, ...], Callable[[str], Mapping[str, Any]]]:
        def apply(_receipt: str) -> Mapping[str, Any]:
            if not set_enabled(app, on):
                raise ActionRefused(
                    "compile_failed", result={"text": "The PC could not save the setting."}
                )
            return {"text": f"The nightly check is {'on' if on else 'off'}."}

        return (f"Nightly check {'on' if on else 'off'}",), apply

    def _name(
        self, check: NightlyCheck, name: str, choice: str
    ) -> tuple[tuple[str, ...], Callable[[str], Mapping[str, Any]]]:
        book = check.names
        row = next((one for one in book.rows() if one.key == name), None) if book else None
        if book is None or row is None:
            raise ActionRefused("choice_unavailable")
        value, shown = "", AUTOMATIC
        if choice:
            found = next((pair for pair in row.choices if key_of(pair[0]) == choice), None)
            if found is None:
                raise ActionRefused("choice_unavailable")
            value, shown = found

        def apply(_receipt: str) -> Mapping[str, Any]:
            try:
                book.set(name, value)
            except (OSError, ValueError) as error:
                raise ActionRefused(
                    "compile_failed", result={"text": "The PC could not save the name."}
                ) from error
            return {"text": "Saved."}

        return (f"{row.label}: {shown[:120]}",), apply


HANDLER = NightlyCheckHandler()

__all__ = ["CONTROL", "FEATURE", "HANDLER", "SECTION", "NightlyCheckHandler", "body_of", "key_of"]
