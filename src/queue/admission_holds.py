# Subsystem: Queue
# Role: The in-memory admission holds: the image runtime refused work, ComfyUI does not start (COMFY-LISTS), or a
#       graphics card fault has no health-probe answer (GPU-PROBE-SILENT-HOLD), or one model keeps failing
#       (BRAKE-PER-MODEL), or one kind of in-app work runs out of memory (OOM-FIRST-AID).

"""Which QUEUED jobs wait because a runtime will not take them.

Every hold is about this PC. A job of the Mac (``not_on_this_pc``) waits for one of them only: a runtime refusal that is
not about the WebUI alone (a second StableNew runs, or the cause is unknown), because that is no engine's problem.
The holds are independent, so several can be in force at once. ``JobQueue`` owns
the one instance and calls it under its own lock; nothing here locks, persists or notifies.
"""

from __future__ import annotations

from typing import Any

from src.queue.backend_dependency import DependencyAssessment
from src.queue.job_model_key import job_model

#: ``classify_job`` reason codes of the work that runs on ComfyUI.
COMFY_REASONS = frozenset({"comfy_video_workflow", "comfy_image"})

#: The owner name whose hold covers all GPU work (``gpu_probe_hold``) and stands beside the other two.
GPU_PROBE_OWNER = "gpu_probe"

#: OOM-FIRST-AID: the work that runs on neither Forge nor ComfyUI and can be held alone: ``classify_job`` reason -> name.
KIND_NAMES = {"svd_native": "SVD", "diffusers_image": "Diffusers"}


class AdmissionHolds:
    def __init__(self) -> None:
        self._gpu_probe: dict[str, Any] | None = None
        self._runtime: dict[str, Any] | None = None
        self._comfy: dict[str, Any] | None = None
        #: ``(comfy, model key)`` -> hold. Each covers one model's jobs on one engine, beside every other hold.
        self._models: dict[tuple[bool, str], dict[str, Any]] = {}
        #: ``KIND_NAMES`` key -> hold. Each covers that kind of job only, beside every other hold.
        self._kinds: dict[str, dict[str, Any]] = {}

    def place_model(
        self, reason: str, model_key: str, model: str, owner: str, comfy_only: bool
    ) -> bool:
        """Hold one model's jobs on one engine until ``owner`` releases it. Returns whether anything changed."""

        record: dict[str, Any] = {
            "reason": reason,
            "webui_only": not comfy_only,
            "until_restart": True,
            "owner": owner,
            "model": model,
        }
        if comfy_only:
            record["comfy_only"] = True
        previous = self._models.get((comfy_only, model_key))
        self._models[(comfy_only, model_key)] = record
        return previous != record

    def place_kind(self, reason: str, kind: str, owner: str) -> bool:
        """Hold one kind of in-app work until ``owner`` releases it. Returns whether anything changed."""

        if kind not in KIND_NAMES:
            raise ValueError(f"Unknown kind of work: {kind}")
        record = {
            "reason": reason,
            "webui_only": False,
            "until_restart": True,
            "owner": owner,
            "kind": kind,
        }
        previous, self._kinds[kind] = self._kinds.get(kind), record
        return previous != record

    def place(
        self, reason: str, webui_only: bool, until_restart: bool, owner: str, comfy_only: bool
    ) -> tuple[bool, bool]:
        """``(newly applied, anything changed)``. A runtime hold never replaces an ``until_restart`` one."""

        record: dict[str, Any] = {"reason": str(reason or ""), "webui_only": bool(webui_only)}
        if until_restart:
            record.update(until_restart=True, **({"owner": owner} if owner else {}))
        if owner == GPU_PROBE_OWNER:
            previous, self._gpu_probe = self._gpu_probe, record
            return previous is None, previous != record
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

        if owner == GPU_PROBE_OWNER:
            held, self._gpu_probe = self._gpu_probe is not None, None
            return held
        for key, model_hold in self._models.items():
            if owner and model_hold["owner"] == owner:
                del self._models[key]
                return True
        for kind, kind_hold in self._kinds.items():
            if owner and kind_hold["owner"] == owner:
                del self._kinds[kind]
                return True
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
        """The first of ``infos``."""

        return next(iter(self.infos(owner)), None)

    def infos(self, owner: str = "") -> list[dict[str, Any]]:
        """The holds ``owner`` placed, or all: the runtime's first, then ComfyUI's, the card's, one kind's and single models'."""

        holds = (
            self._runtime,
            self._comfy,
            self._gpu_probe,
            *self._kinds.values(),
            *self._models.values(),
        )
        return [
            dict(hold)
            for hold in holds
            if hold is not None and (not owner or hold.get("owner") == owner)
        ]

    def summary(self, queued: list[tuple[DependencyAssessment, Any]]) -> dict[str, Any]:
        """The holds' part of ``JobQueue.dispatch_summary``.

        ``held_comfy`` and ``held_gpu_probe`` are parts of its ``held_admission`` and may count the same job.
        ``held_model`` is the part that only a hold on the job's model keeps back.
        """

        model_only = [
            hold
            for assessment, job in queued
            if not self._holds_engine(assessment)
            and (hold := self._model_hold(assessment, job)) is not None
        ]
        return {
            "admission_hold": self.info(),
            "held_comfy": sum(self.holds_for_comfy(assessment) for assessment, _job in queued),
            "comfy_hold": dict(self._comfy) if self._comfy is not None else None,
            "held_gpu_probe": sum(
                self.holds_for_gpu_probe(assessment) for assessment, _job in queued
            ),
            "gpu_probe_hold": dict(self._gpu_probe) if self._gpu_probe is not None else None,
            "held_model": len(model_only),
            "model_holds": [dict(hold) for hold in self._models.values() if hold in model_only],
        }

    def holds_for_comfy(self, assessment: DependencyAssessment) -> bool:
        return self._comfy is not None and assessment.reason in COMFY_REASONS

    def holds_for_gpu_probe(self, assessment: DependencyAssessment) -> bool:
        return self._gpu_probe is not None and assessment.held_by_gpu_loss

    def _model_hold(self, assessment: DependencyAssessment, job: Any) -> dict[str, Any] | None:
        if not self._models:
            return None  # no model is held: no record is read
        comfy = assessment.reason in COMFY_REASONS
        if not comfy and not assessment.held_by_webui_outage:
            return None  # neither engine runs it
        return self._models.get((comfy, job_model(job)[0]))

    def holds(self, assessment: DependencyAssessment, job: Any) -> bool:
        return self._holds_engine(assessment) or self._model_hold(assessment, job) is not None

    def _holds_engine(self, assessment: DependencyAssessment) -> bool:
        if self.holds_for_comfy(assessment) or self.holds_for_gpu_probe(assessment):
            return True
        if assessment.reason in self._kinds:
            return True
        hold = self._runtime
        return hold is not None and (not hold["webui_only"] or assessment.held_by_webui_outage)


__all__ = ["COMFY_REASONS", "GPU_PROBE_OWNER", "KIND_NAMES", "AdmissionHolds"]
