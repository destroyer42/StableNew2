# Subsystem: Queue
# Role: The two in-memory admission holds: the image runtime refused work, or ComfyUI does not start (COMFY-LISTS).

"""Which QUEUED jobs wait because a runtime will not take them.

The holds are independent, so a Forge refusal and a ComfyUI that does not start can both be in force. ``JobQueue`` owns
the one instance and calls it under its own lock; nothing here locks, persists or notifies.
"""

from __future__ import annotations

from typing import Any

from src.queue.backend_dependency import DependencyAssessment

#: ``classify_job`` reason codes of the work that runs on ComfyUI.
COMFY_REASONS = frozenset({"comfy_video_workflow", "comfy_image"})


class AdmissionHolds:
    def __init__(self) -> None:
        self._runtime: dict[str, Any] | None = None
        self._comfy: dict[str, Any] | None = None

    def place(
        self, reason: str, webui_only: bool, until_restart: bool, owner: str, comfy_only: bool
    ) -> tuple[bool, bool]:
        """``(newly applied, anything changed)``. A runtime hold never replaces an ``until_restart`` one."""

        record: dict[str, Any] = {"reason": str(reason or ""), "webui_only": bool(webui_only)}
        if until_restart:
            record.update(until_restart=True, **({"owner": owner} if owner else {}))
        if comfy_only:
            record["comfy_only"] = True
            previous, self._comfy = self._comfy, record
            return previous is None, previous != record
        previous = self._runtime
        if previous and previous.get("until_restart") and not until_restart:
            return False, False
        self._runtime = record
        return previous is None, previous != record

    def release(self, owner: str) -> bool:
        """An ``until_restart`` hold goes to its owner only; any other goes to anyone."""

        if owner and self._comfy is not None and self._comfy.get("owner") == owner:
            self._comfy = None
            return True
        hold = self._runtime
        if hold is None or (
            hold.get("until_restart") and (not owner or hold.get("owner") != owner)
        ):
            return False
        self._runtime = None
        return True

    def info(self, owner: str = "") -> dict[str, Any] | None:
        """The hold ``owner`` placed; with no owner the runtime's hold first, then ComfyUI's."""

        for hold in (self._runtime, self._comfy):
            if hold is not None and (not owner or hold.get("owner") == owner):
                return dict(hold)
        return None

    def summary(self, queued: list[DependencyAssessment]) -> dict[str, Any]:
        """The holds' part of ``JobQueue.dispatch_summary``; ``held_comfy`` is part of its ``held_admission``."""

        return {
            "admission_hold": self.info(),
            "held_comfy": sum(self.holds_for_comfy(assessment) for assessment in queued),
            "comfy_hold": dict(self._comfy) if self._comfy is not None else None,
        }

    def holds_for_comfy(self, assessment: DependencyAssessment) -> bool:
        return self._comfy is not None and assessment.reason in COMFY_REASONS

    def holds(self, assessment: DependencyAssessment) -> bool:
        if self.holds_for_comfy(assessment):
            return True
        hold = self._runtime
        return hold is not None and (not hold["webui_only"] or assessment.held_by_webui_outage)


__all__ = ["COMFY_REASONS", "AdmissionHolds"]
