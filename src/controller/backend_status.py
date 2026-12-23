# Subsystem: Controller
# Role: Maps what the app already knows about Forge/WebUI and ComfyUI to the status bar's real state (BACKEND-STATUS-TRUE).

"""Real backend status for the status bar: what Forge and ComfyUI are doing, with "Error" only for a real failure.

The mapping is a pure function of facts the app already holds (the connection controller's state and last start
failure, the owned WebUI/Comfy process managers, the outage coordinator's snapshot, the in-memory model residency).
It starts, stops, probes and loads nothing: no network call, no GPU or model work, no new polling. The readers
(:class:`BackendStatusSource`) only read attributes and cheap projections, so they are safe on the Tk thread.

A planned stop (the runtime hand-off releasing Forge for a ComfyUI/SVD/Diffusers job) and the startup hold are states,
never errors, and do not offer Launch/Retry as if something broke. Error is reserved for a crash, a failed start, a
runtime the outage coordinator reports unavailable or needing action, or a runtime that answered before and no longer
does with nothing planned to explain it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.api.forge_model_residency import (
    LOADED,
    UNLOADED,
    get_model_residency,
    short_model_name,
)
from src.controller.webui_connection_controller import WebUIConnectionState

GREEN = "green"
YELLOW = "yellow"
ORANGE = "orange"
RED = "red"
GRAY = "gray"

#: Outage coordinator health values (``WebUIHealth`` string values) this mapping reads.
_OUTAGE_UNVERIFIED = "unverified"
_OUTAGE_RECOVERING = "recovering"
_OUTAGE_UNAVAILABLE = "unavailable"
_OUTAGE_ACTION_REQUIRED = "operator_action_required"

_DETAIL_LIMIT = 200


@dataclass(frozen=True, slots=True)
class BackendStatus:
    """One backend's status line: its text and colour, the reason for hover, and which recovery buttons make sense."""

    text: str
    color: str
    detail: str = ""
    is_error: bool = False
    can_launch: bool = False
    can_retry: bool = False


@dataclass(frozen=True, slots=True)
class ForgeFacts:
    """Everything the WebUI/Forge mapping reads (all of it already held in memory)."""

    connection: WebUIConnectionState | None = None
    label: str = "Forge"
    outage_status: str | None = None
    outage_message: str = ""
    start_not_needed: bool = False
    process_running: bool = False
    process_owned: bool = False
    starting: bool = False
    planned_stop_reason: str | None = None
    crash_note: str | None = None
    start_failure: str | None = None
    ever_ready: bool = False
    model_state: str = "unknown"
    model_name: str | None = None
    explicit_failure: str | None = None


@dataclass(frozen=True, slots=True)
class ComfyFacts:
    manager_present: bool = False
    running: bool = False
    exited_unexpectedly: bool = False
    exit_note: str = ""


def _clip(text: object) -> str:
    return " ".join(str(text or "").split())[:_DETAIL_LIMIT]


_STOP_REASON_TEXT = {
    "comfy": (
        "stopped for ComfyUI job",
        "Forge was stopped on purpose to free the GPU for a ComfyUI job.",
    ),
    "svd_native": (
        "stopped for video job",
        "Forge was stopped on purpose to free the GPU for a video job.",
    ),
    "diffusers": (
        "stopped for picture job",
        "Forge was stopped on purpose to free the GPU for a Diffusers picture job.",
    ),
}


def _planned_stop_text(reason: str, label: str) -> tuple[str, str]:
    known = _STOP_REASON_TEXT.get(reason)
    if known is not None:
        text, why = known
        return text, why.replace("Forge", label) + " It starts again when a picture job needs it."
    if reason.startswith("swap_to_"):
        return (
            "stopped to switch runtime",
            f"{label} was stopped on purpose to switch the WebUI runtime.",
        )
    return (
        "stopped by StableNew",
        f"{label} was stopped by StableNew on purpose. It starts again when a job needs it.",
    )


def derive_forge_status(facts: ForgeFacts) -> BackendStatus:
    """The real state of the WebUI runtime (Forge or A1111), as one status line."""

    label = facts.label or "Forge"
    conn = facts.connection
    if conn is WebUIConnectionState.DISABLED:
        return BackendStatus(
            f"{label}: disabled", GRAY, "The WebUI backend is switched off in the settings."
        )

    outage = facts.outage_status
    if conn is WebUIConnectionState.READY and outage not in (
        _OUTAGE_UNAVAILABLE,
        _OUTAGE_ACTION_REQUIRED,
    ):
        if facts.model_state == LOADED:
            name = short_model_name(facts.model_name)
            text = f"{label}: model loaded ({name})" if name else f"{label}: model loaded"
            return BackendStatus(text, GREEN, f"{label} is running with a checkpoint loaded.")
        if facts.model_state == UNLOADED:
            return BackendStatus(
                f"{label}: running, model unloaded",
                GREEN,
                f"{label} is running; the checkpoint was unloaded to free VRAM.",
            )
        return BackendStatus(f"{label}: running", GREEN, f"{label} is running and answering.")

    if facts.starting or conn is WebUIConnectionState.CONNECTING or outage == _OUTAGE_RECOVERING:
        detail = (
            _clip(facts.outage_message) if outage == _OUTAGE_RECOVERING else f"{label} is starting."
        )
        return BackendStatus(f"{label}: starting", YELLOW, detail or f"{label} is starting.")

    if facts.crash_note:
        return BackendStatus(
            f"{label}: Error",
            RED,
            _clip(f"{label} stopped unexpectedly: {facts.crash_note}"),
            is_error=True,
            can_launch=True,
            can_retry=True,
        )

    if outage in (_OUTAGE_UNAVAILABLE, _OUTAGE_ACTION_REQUIRED):
        return BackendStatus(
            f"{label}: Error",
            RED,
            _clip(facts.outage_message) or f"{label} is unavailable and needs attention.",
            is_error=True,
            can_launch=True,
            can_retry=True,
        )

    failure = facts.start_failure or facts.explicit_failure
    if failure:
        return BackendStatus(
            f"{label}: Error",
            RED,
            _clip(f"{label} did not start: {failure}"),
            is_error=True,
            can_launch=True,
            can_retry=True,
        )

    if facts.planned_stop_reason and not facts.process_running:
        text, why = _planned_stop_text(facts.planned_stop_reason, label)
        return BackendStatus(f"{label}: {text}", GRAY, why, can_launch=True)

    if facts.start_not_needed:
        return BackendStatus(
            f"{label}: off, not needed", GRAY, _clip(facts.outage_message), can_launch=True
        )

    if outage == _OUTAGE_UNVERIFIED:
        return BackendStatus(
            f"{label}: checking",
            YELLOW,
            f"StableNew is verifying {label} after start; picture jobs wait until it is ready.",
        )

    if conn is WebUIConnectionState.ERROR and facts.ever_ready:
        return BackendStatus(
            f"{label}: not reachable",
            RED,
            f"{label} answered earlier in this session and no longer does, and nothing was planned.",
            is_error=True,
            can_launch=True,
            can_retry=True,
        )

    return BackendStatus(
        f"{label}: not running",
        GRAY,
        f"{label} is not running. It starts when a picture job needs it, or press Launch.",
        can_launch=True,
        can_retry=True,
    )


def derive_comfy_status(facts: ComfyFacts) -> BackendStatus:
    """The real state of the managed ComfyUI process."""

    if facts.running:
        return BackendStatus(
            "ComfyUI: running", GREEN, "ComfyUI is running (started by StableNew)."
        )
    if facts.exited_unexpectedly:
        return BackendStatus(
            "ComfyUI: Error",
            RED,
            _clip(f"ComfyUI stopped on its own. {facts.exit_note}".strip()),
            is_error=True,
        )
    return BackendStatus(
        "ComfyUI: stopped",
        GRAY,
        "StableNew has no ComfyUI process running. It starts when a ComfyUI job needs it.",
    )


def _coerce_state(state: object) -> WebUIConnectionState | None:
    if isinstance(state, WebUIConnectionState):
        return state
    text = str(state or "").strip().lower()
    if text == "connected":  # the legacy app-state string for READY
        return WebUIConnectionState.READY
    try:
        return WebUIConnectionState(text)
    except ValueError:
        return None


class BackendStatusSource:
    """Reads the facts for the status bar from the objects that already own them (no network, no side effects)."""

    def __init__(
        self,
        *,
        connection_controller: Any = None,
        webui_manager_getter: Callable[[], Any] | None = None,
        outage_snapshot_getter: Callable[[], dict[str, Any] | None] | None = None,
        comfy_manager_getter: Callable[[], Any] | None = None,
    ) -> None:
        self._connection = connection_controller
        self._webui_manager = webui_manager_getter or (lambda: None)
        self._outage = outage_snapshot_getter or (lambda: None)
        self._comfy_manager = comfy_manager_getter or _global_comfy_manager

    def forge_facts(self, hint: object = None) -> ForgeFacts:
        connection = self._connection
        state = _coerce_state(hint)
        if connection is not None:
            # Launch/Retry project CONNECTING before their work starts; the controller flips a moment later.
            if state is not WebUIConnectionState.CONNECTING:
                state = _safely(connection.get_state) or state
        manager = _safely(self._webui_manager)
        outage = _safely(self._outage) or {}
        residency = get_model_residency()
        display = getattr(manager, "display_facts", None)
        running = bool(_safely(lambda: manager.is_running())) if manager is not None else False
        identity = (
            str(getattr(manager, "runtime_identity", "") or "") if manager is not None else ""
        )
        return ForgeFacts(
            connection=state,
            label="A1111" if identity == "a1111_webui" else "Forge",
            outage_status=str(outage.get("status")) if outage.get("status") else None,
            outage_message=str(outage.get("message") or ""),
            start_not_needed=outage.get("start_not_needed") is True,
            process_running=running,
            process_owned=bool(getattr(manager, "owns_process", False))
            if manager is not None
            else False,
            starting=bool(_safely(lambda: manager.is_starting_up()))
            if manager is not None
            else False,
            planned_stop_reason=_str_or_none(getattr(display, "last_stop_reason", None)),
            crash_note=_str_or_none(getattr(display, "last_crash_note", None)),
            start_failure=_str_or_none(getattr(connection, "start_failure", None)),
            ever_ready=bool(getattr(connection, "ready_epoch", 0)),
            model_state=residency.state,
            model_name=residency.name,
        )

    def comfy_facts(self) -> ComfyFacts:
        manager = _safely(self._comfy_manager)
        if manager is None:
            return ComfyFacts()
        running = bool(_safely(manager.is_running))
        # StableNew's own stop() forgets the manager, so a manager that still holds a dead process ended on its own.
        exited = not running and bool(getattr(manager, "owns_process", False))
        note = "See the ComfyUI log." if exited else ""
        return ComfyFacts(
            manager_present=True, running=running, exited_unexpectedly=exited, exit_note=note
        )

    def collect(self, hint: object = None) -> tuple[BackendStatus, BackendStatus]:
        return derive_forge_status(self.forge_facts(hint)), derive_comfy_status(self.comfy_facts())


def _global_comfy_manager() -> Any:
    from src.video.comfy_process_manager import get_global_comfy_process_manager

    return get_global_comfy_process_manager()


def _safely(getter: Callable[[], Any]) -> Any:
    try:
        return getter()
    except (
        AttributeError,
        TypeError,
        ValueError,
        KeyError,
        RuntimeError,
        OSError,
    ):  # a status read never raises into the GUI
        return None


def _str_or_none(value: object) -> str | None:
    return str(value) if isinstance(value, str) and value else None


__all__ = [
    "BackendStatus",
    "BackendStatusSource",
    "ComfyFacts",
    "ForgeFacts",
    "derive_comfy_status",
    "derive_forge_status",
]
