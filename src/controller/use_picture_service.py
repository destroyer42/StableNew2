"""PHONE-PICTURE-TOOLS slice 3: "Use this picture" for the PC's Review, on the phone's own logic (no Tk).

Availability, the reason a tool is greyed, the filled-in form and the job all come from ``phone_control.use_picture``,
the handler the phone's requests go to, so both sides queue the same job. Names, order and one-line explanations are
read from the phone's own wording file. Every method here reads disk and must be called off the UI thread.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.phone_control import paint_part, use_picture
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    StillWorking,
)
from src.app.review_gateway_protocol import ActionInput
from src.assets.hidden_checkpoints import visible_checkpoints
from src.controller.reprocess_admission import submit_reprocess_njrs

LARGER = "larger"
PART = paint_part.TOOL
#: The cards, in the phone's order (its ``tools.js``): the handler's tools, then Change a part, which the PC does in
#: Review's mask editor, and Make it larger, which it does in the Extend Canvas editor.
CARD_ORDER: tuple[str, ...] = (*use_picture.TOOLS, PART, LARGER)

_WORDING = (
    Path(__file__).resolve().parents[2]
    / "services/review_gateway/review_gateway/static/core/labels/usepicture.js"
)
_REFUSALS = {
    "setting_invalid": "A setting is out of range.",
    "source_changed": "The picture changed on the PC.",
    "not_an_image": "This is not a picture the tool can use.",
    "model_unavailable": "The PC has no checkpoint that can do this.",
    "compile_failed": "The PC could not prepare this job.",
}
_WAIT_SECONDS = 300.0


def wording(path: Path = _WORDING) -> dict[str, Any]:
    """The phone's "Use this picture" wording: the strict JSON between its two markers."""

    text = path.read_text(encoding="utf-8")
    found = text.split("/* labels:begin */", 1)[1].split("/* labels:end */", 1)[0]
    loaded: dict[str, Any] = json.loads(found)
    return loaded


@dataclass(frozen=True)
class Card:
    key: str
    title: str
    summary: str
    why: str = ""  # why it is greyed; "" when it can run


def cards(words: Mapping[str, Any]) -> tuple[Card, ...]:
    return tuple(
        Card(
            key,
            str(words[key]["title"]),
            str(words[key]["summary"]),
            use_picture.tool_problem(key) if key in use_picture.TOOLS else "",
        )
        for key in CARD_ORDER
    )


def refusal_words(refused: ActionRefused, words: Mapping[str, Any]) -> str:
    why = str((refused.result or {}).get("why") or "")
    if not why and refused.detail == "prompt_required":
        why = str(words["words_needed"])
    return why or _REFUSALS.get(refused.detail, "The PC could not do this.")


class _Host:
    """What the handler reads from the PC, as ``PhonePreviewHost`` reads it."""

    def __init__(self, controller: Any, entries: Sequence[Any]) -> None:
        self._controller = controller
        self._entries = tuple(entries)

    def gateway_models(self) -> tuple[str, ...]:
        offered = visible_checkpoints(self._entries)
        names = (str(getattr(entry, "name", entry) or "").strip() for entry in offered)
        return tuple(dict.fromkeys(name for name in names if name))

    def image_baseline(self, path: Path) -> dict[str, Any]:
        return dict(self._controller.extract_reprocess_baseline(path) or {})


def model_entries(controller: Any) -> tuple[Any, ...]:
    """The checkpoint list the model picker has. Memory only: call it on the UI thread."""

    resources = getattr(getattr(controller, "app_state", None), "resources", None)
    entries = resources.get("models") if isinstance(resources, Mapping) else None
    return tuple(entries or ())


class PictureSource:
    """One picture's "Use this picture" requests."""

    def __init__(
        self,
        controller: Any,
        path: Path,
        entries: Sequence[Any],
        handler: use_picture.UsePictureHandler | None = None,
    ) -> None:
        self.path = Path(path)
        self._context = ControlContext(host=_Host(controller, entries))
        self._handler = handler or use_picture.HANDLER
        self._digest = ""

    def form(self, tool: str, checkpoint: str | None = None) -> dict[str, Any]:
        """The filled-in form, as the phone is sent it. Raises ``ActionRefused``."""

        asked = {"tool": tool} | ({"checkpoint": checkpoint} if checkpoint else {})
        try:
            self.compile(asked)
        except ActionRefused as refused:
            if refused.detail == "prompt_required" and refused.settings:
                return dict(refused.settings)
            raise
        raise ActionRefused("compile_failed")  # unreachable: no words were sent

    def compile(
        self,
        settings: Mapping[str, Any],
        cancel: threading.Event | None = None,
    ) -> CompiledAction:
        """What would be queued for ``settings``, waiting while the map is made. Raises ``ActionRefused``."""

        if not self._digest:
            self._digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        cancel = cancel or threading.Event()
        options = ActionInput(settings=tuple(settings.items()))
        deadline = time.monotonic() + _WAIT_SECONDS
        while True:
            try:
                return self._handler.compile_action(
                    self._context, use_picture.ACTION, self.path, self._digest, (), options
                )
            except StillWorking:
                if cancel.wait(0.1) or time.monotonic() > deadline:
                    raise ActionRefused(
                        "compile_failed",
                        result={"why": "The PC took too long to read this picture. Try again."},
                    ) from None


def queue(
    compiled: CompiledAction,
    job_service: Any,
    submit: Callable[..., int] = submit_reprocess_njrs,
) -> int:
    """Admit the checked job through the desktop's admission, which records the warnings shown as accepted."""

    compiled.require_current()
    return submit(job_service, list(compiled.records))


__all__ = [
    "CARD_ORDER",
    "LARGER",
    "PART",
    "Card",
    "PictureSource",
    "cards",
    "model_entries",
    "queue",
    "refusal_words",
    "wording",
]
