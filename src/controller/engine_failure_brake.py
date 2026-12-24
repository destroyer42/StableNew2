# Subsystem: Controller
# Role: Hold one engine's jobs, or one model's, after three quick, identical engine failures in a row
#       (BURST-FAILURE-BRAKE, BRAKE-PER-MODEL).

"""One broken engine must not fail a whole batch.

Only an error the engine itself reported for work it accepted counts: Forge's HTTP 5xx answer, or ComfyUI's
``execution_error`` for a prompt. A refusal by StableNew, an HTTP 4xx, and an error whose type names the job's own input
(a missing file, a wrong value) do not count, and neither does a job that produced something first. Three such failures
in a row, each quick and with the same text once ids, numbers and paths are removed, place one of the queue's existing
admission holds for that engine only. The third job goes back to the queue: the engine answered with an error and there
is no output, so its failure is certain. A success, or any other failure, on that engine starts the count again.

The hold covers one model's jobs only when all three jobs ran on that model and the error says its files could not be
loaded (``_MODEL_FAULT``). Everything else, an unclear cause included, holds the whole engine. When the next job, on
another model, fails with the same error, it is no longer one model's fault: that holds the engine at once.

Only the operator releases the hold (the shared "Try again", or a restart). The count survives a release, so the next
identical failure puts the hold straight back; for a held model that stays so while other models work. Nothing is persisted and nothing is started here.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from src.api.webui_failure_evidence import FailureAssessment, FailureCategory
from src.controller.video_backend_hold import (
    GPU_QUARANTINED,
    NOT_HELD,
    TRIED,
    hold_remedy,
    video_backend_hold_info,
)
from src.queue.admission_holds import KIND_NAMES
from src.queue.dispatch_evidence import assess_dispatch, withhold_requeue_after_progress
from src.queue.job_model_key import job_model
from src.queue.job_queue import JobQueue
from src.queue.video_backend_failure import runs_on_comfy
from src.utils import LogContext, log_with_ctx

logger = logging.getLogger(__name__)

HOLD_OWNER = "failure_brake"
FAILURES_TO_HOLD = 3
#: "Quick": from the job's start to its failure. The burst this is for took 2 to 8 seconds a job.
QUICK_FAILURE_S = 60.0
BRAKE_REMEDY = "Try again, or check that engine on the PC"
FORGE, COMFY = "Forge", "ComfyUI"
_TEXT_LIMIT = 100
_MODEL_LIMIT = 60
#: Room for the reasons of several holds beside the remedy (the phone shows 300 characters).
_REASONS_LIMIT = 230
#: How ``comfy_workflow_backend`` words a prompt that ComfyUI itself ended with an error.
_COMFY_FAILED = re.compile(r"Comfy workflow failed for prompt_id '[^']*': (?P<detail>.+)", re.S)
#: Errors about what the job asked for. They are the job's own, however many jobs share the mistake.
_JOB_FAULT = re.compile(
    r"\b(FileNotFoundError|IsADirectoryError|NotADirectoryError|UnidentifiedImageError|KeyError|ValueError|TypeError"
    r"|ValidationError|HTTPException)\b|no such file|not found|does not exist",
    re.I,
)
#: Errors that say a model's own files do not load.
_MODEL_FAULT = re.compile(
    r"state[_ ]dict|size mismatch for|could not detect model type|InvalidHeader|HeaderTooLarge|HeaderTooSmall"
    r"|MetadataIncompleteBuffer|deserializing header",
    re.I,
)
#: What makes such an error unclear: the card, memory, disk or connection, or a part that is not the model itself.
_NOT_MODEL = re.compile(
    r"cuda|cudnn|memory|paging file|os error|device|driver|connection|lora|control_?net|\bvae\b|autoencoder",
    re.I,
)
_PATH = re.compile(r"""(?:[A-Za-z]:[\\/]|\\\\|(?<![\w/])/(?=[\w.-]+/))[^\s'"]*""")
_ID = re.compile(r"\b(?=[0-9a-f-]*\d)[0-9a-f]{8,}(?:-[0-9a-f]{4,})*\b", re.I)
_NUMBER = re.compile(r"\b0x[0-9a-f]+\b|\d+(?:\.\d+)?", re.I)


def stable_error(text: str) -> str:
    """The part of an error that is the same for every job: no path, id or number."""

    for pattern, word in ((_PATH, "<path>"), (_ID, "<id>"), (_NUMBER, "#")):
        text = pattern.sub(word, text)
    return " ".join(text.split())


def _seconds_run(job: Any) -> float:
    started = getattr(job, "started_at", None)
    if not isinstance(started, datetime):
        return float("inf")
    now = datetime.now(UTC) if started.tzinfo else datetime.now(UTC).replace(tzinfo=None)
    return (now - started).total_seconds()


def _made_a_segment(result: Mapping[str, Any] | None) -> bool:
    metadata = (result or {}).get("metadata")
    sequence = metadata.get("sequence_artifact") if isinstance(metadata, Mapping) else None
    return isinstance(sequence, Mapping) and bool(sequence.get("completed_segments"))


def failure_evidence(exc: BaseException | None, result: dict[str, Any] | None) -> dict[str, Any]:
    """The typed failure evidence an exception or a failed result carries, or an empty mapping."""
    evidence: Any = None
    if exc is not None:
        from src.api.webui_failure_evidence import build_failure_evidence

        evidence = build_failure_evidence(exc)
    elif isinstance(result, dict):
        metadata = result.get("metadata") or {}
        evidence = metadata.get("failure_evidence") if isinstance(metadata, dict) else None
    return evidence if isinstance(evidence, dict) else {}


def certain_engine_error(
    job: Any, result: dict[str, Any] | None, exc: BaseException | None
) -> tuple[str | None, str, FailureAssessment]:
    """``(engine, the engine's own error text, assessment)``.

    The text is empty unless the engine itself answered this job with an error and nothing was produced before it:
    only then is the failure certain. Shared by the brake and the memory first aid.
    """

    assessment, runs_webui = assess_dispatch(job, result=result, exc=exc)
    # The queue's own progress rule: output or a checkpoint means the engine did work for this job.
    certain = withhold_requeue_after_progress(
        replace(assessment, safe_to_requeue=True), job, result
    )
    text = str(exc if exc is not None else (result or {}).get("error") or "")
    engine = COMFY if runs_on_comfy(job) else FORGE if runs_webui else None
    if engine == COMFY:
        match = _COMFY_FAILED.search(text)
        text = match["detail"] if match else ""
    elif (
        assessment.category is not FailureCategory.DISPATCHED_HTTP_ERROR
        or (assessment.http_status or 0) < 500
    ):
        text = ""
    if _made_a_segment(result):
        certain = replace(certain, safe_to_requeue=False)
    if not certain.safe_to_requeue:
        text = ""
    return engine, text, certain


class EngineFailureBrake:
    """Counts identical engine failures in a row, per engine. Called by the one queue worker."""

    def __init__(self, job_queue: JobQueue) -> None:
        self._queue = job_queue
        #: engine -> the error, how often in a row, and the models of the last ``FAILURES_TO_HOLD`` of those jobs.
        self._streaks: dict[str, tuple[str, int, tuple[str, ...]]] = {}
        #: (engine, model) -> the error that held this model, until it works or fails in another way.
        self._model_errors: dict[tuple[str, str], str] = {}

    def observe_success(self, job: Any) -> None:
        engine = COMFY if runs_on_comfy(job) else FORGE
        self._streaks.pop(engine, None)
        self._model_errors.pop((engine, job_model(job)[0]), None)

    def forget_streak(self, engine: str) -> None:
        """A failure that is handled elsewhere (a memory error) ends the run of identical ones."""

        self._streaks.pop(engine, None)

    def _engine_error(
        self, job: Any, result: dict[str, Any] | None, exc: BaseException | None
    ) -> tuple[str | None, str, FailureAssessment]:
        """``(engine, stable error, assessment)``; the error is empty when this failure is not the engine's."""

        engine, text, certain = certain_engine_error(job, result, exc)
        if _JOB_FAULT.search(text) or _seconds_run(job) > QUICK_FAILURE_S:
            text = ""
        return engine, stable_error(text), certain

    def assess(
        self, job: Any, *, result: dict[str, Any] | None = None, exc: BaseException | None = None
    ) -> FailureAssessment | None:
        """The assessment under which the third failed job goes back to QUEUED, or ``None`` to publish its failure."""

        engine, error, assessment = self._engine_error(job, result, exc)
        if engine is None:
            return None
        key, model = job_model(job)
        held_before = bool(error) and self._model_errors.get((engine, key)) == error
        if not held_before:
            self._model_errors.pop((engine, key), None)
        if not error:
            self._streaks.pop(engine, None)
            return None
        previous, count, models = self._streaks.get(engine, ("", 0, ()))
        count, models = (count + 1, models) if previous == error else (1, ())
        models = (*models, key)[-FAILURES_TO_HOLD:]
        self._streaks[engine] = (error, count, models)
        tripped = count >= FAILURES_TO_HOLD
        if not (tripped or held_before) or self._queue.is_gpu_quarantined() is True:
            return None
        of_model = bool(key) and _MODEL_FAULT.search(error) and not _NOT_MODEL.search(error)
        if not tripped or (of_model and set(models) == {key}):
            self._model_errors[(engine, key)] = error
            reason = (
                f"{model[:_MODEL_LIMIT]} on {engine}: {FAILURES_TO_HOLD} jobs in a row failed with "
                f"the same error: {error[:_TEXT_LIMIT].rstrip(' .')}"
            )
            self._queue.hold_model_dispatch(
                reason=reason,
                model_key=key,
                model=model,
                owner=HOLD_OWNER,
                comfy_only=engine == COMFY,
            )
            self._log(logging.WARNING, "model_hold_placed", reason, job.job_id)
            return assessment
        reason = (
            f"{engine} failed {FAILURES_TO_HOLD} jobs in a row with the same error: "
            f"{error[:_TEXT_LIMIT].rstrip(' .')}"
        )
        self._queue.hold_admission_dispatch(
            reason=reason,
            webui_only=engine == FORGE,
            comfy_only=engine == COMFY,
            until_restart=True,
            owner=HOLD_OWNER,
        )
        self._log(logging.WARNING, "hold_placed", reason, job.job_id)
        return assessment

    def try_again(self) -> str:
        if self._queue.is_gpu_quarantined() is True:
            return GPU_QUARANTINED
        released = False
        while self._queue.release_admission_dispatch(HOLD_OWNER):  # one per held engine or model
            released = True
        if not released:
            return NOT_HELD
        self._log(logging.INFO, "hold_released", "the operator tried again", None)
        return TRIED

    @staticmethod
    def _log(level: int, event: str, reason: str, job_id: str | None) -> None:
        log_with_ctx(
            logger,
            level,
            f"ENGINE_FAILURE_BRAKE | {event}: {reason}",
            ctx=LogContext(job_id=job_id, subsystem="engine_failure_brake"),
            extra_fields={"event": event, "reason": reason},
        )


def engine_hold_info(queue: Any) -> dict[str, Any] | None:
    """The hold that "Try again" releases, for the PC and the phone: ``engine``, ``reason`` and ``remedy``."""

    if queue.is_gpu_quarantined() is True:
        return None
    if queue.admission_hold_info(HOLD_OWNER) is not None:
        holds = queue.admission_hold_infos(HOLD_OWNER)
        reasons = [str(hold["reason"]) for hold in holds]
        if len(reasons) > 1:  # each names its engine or model first, so a cut keeps that
            room = max(40, _REASONS_LIMIT // len(reasons) - 2)
            reasons = [text if len(text) <= room else f"{text[: room - 1]}…" for text in reasons]
        engine = KIND_NAMES.get(str(holds[0].get("kind") or ""), "") or (
            COMFY if holds[0].get("comfy_only") else FORGE
        )
        shown = {"reason": "; ".join(reasons), "engine": engine, "remedy": BRAKE_REMEDY}
        return {**holds[0], **shown}
    video = video_backend_hold_info(queue)
    return {**video, "engine": COMFY, "remedy": hold_remedy(video)} if video is not None else None


__all__ = [
    "BRAKE_REMEDY",
    "FAILURES_TO_HOLD",
    "HOLD_OWNER",
    "QUICK_FAILURE_S",
    "EngineFailureBrake",
    "certain_engine_error",
    "engine_hold_info",
    "stable_error",
]
