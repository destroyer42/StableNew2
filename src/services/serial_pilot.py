"""Opt-in PC composition for one synthetic Mac attempt on the existing Windows worker."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast
from uuid import uuid4

from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.policy_warnings import accepted_warning_keys
from src.queue.job_model import Job, JobStatus
from src.queue.mac_return import left_for_close
from src.queue.serial_attempt import (
    CONSENT_KEY,
    UNREADABLE,
    AttemptConflict,
    AttemptState,
    chosen_worker,
)
from src.queue.serial_attempt_repository import (
    owns_serial_attempt,
    read_attempt,
    read_binding_snapshot,
    release_attempt,
    release_unreadable,
)
from src.queue.serial_attempt_runtime import (
    SerialRecoveryAdapters,
    SerialRoute,
    attempt_route,
    reconcile_serial_attempts,
    refresh_serial_projection,
    return_unsent,
)
from src.services.serial_attempt_service import SerialAttemptService
from src.utils.njr_identity import snapshot_envelope, snapshot_fingerprint
from src.video.serial_attempt_binding import fixture_output_prefix, fixture_payload
from src.video.serial_mac_forward import (
    MacApproval,
    MacConnector,
    MacLinkHold,
    MacUnreachable,
)
from src.video.serial_mac_link import SerialMacLink
from src.video.serial_preview import (
    PREPARED,
    TARGET,
    SerialPreview,
    build_preview,
    consent,
)
from src.video.serial_result_collector import PublicationProbeUnavailable, SerialResultCollector
from src.video.serial_result_contract import PilotResultContract

if TYPE_CHECKING:
    from src.controller.job_service import JobService
    from src.pipeline.pipeline_runner import PipelineRunner, PipelineRunResult
    from src.queue.job_queue import JobQueue
    from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder

logger = logging.getLogger(__name__)

_FOLDERS_REFUSED = (
    "The clip cannot be collected: the output folder and the private folder for unfinished Mac clips "
    "must be two separate, real folders on one drive of this PC. Correct the output folder, restart "
    "StableNew, then press 'Check again'."
)


#: The first question before a release, the same words on the PC and the phone.
RELEASE_QUESTION = (
    "Did you look at ComfyUI on the Mac?\n\n"
    "Yes records this job as failed and lets the Windows queue go on. The job is not sent again. "
    "If the Mac is still rendering it, that clip is not collected."
)
#: The second question, the same words on the PC and the phone.
UNREADABLE_QUESTION = (
    "StableNew cannot read its record of this Mac job. It does not know whether the job was sent. The Mac may "
    "still be working on it, or may have finished it, and a result there is not collected. Releasing it records "
    "the job as failed, never sends it again and lets the queue go on."
)


def _collect_refusal(exc: Exception) -> str:
    """What the owner can do. Never the exception's own text: it may hold paths or remote words."""
    if isinstance(exc, OSError) and exc.errno is not None:
        return (
            "The clip could not be saved on this PC. Check the free space and that StableNew may write "
            "in the output folder, then press 'Check again'."
        )
    if isinstance(exc, RuntimeError):
        return (
            "The frames arrived, but the video could not be made or checked. Check that FFmpeg and "
            "FFprobe work on this PC, then press 'Check again'."
        )
    return (
        "The clip did not pass StableNew's checks, so it was not published. Press 'Check again' once; "
        "if this stays, look at the clip in ComfyUI on the Mac before you release the job."
    )


@dataclass(frozen=True, slots=True)
class SerialPilot(SerialRoute):
    """Trusted dependencies only. Never discover a target or use the Windows Comfy client."""

    target_id: ClassVar[str] = TARGET
    pipeline: PipelineRunner
    builder: VideoWorkflowNjrBuilder
    approval: MacApproval
    # A connector is dead for good after any drop or slow answer, so every dispatch and every
    # later read pass gets a fresh one. Only ``execute`` submits, once per durable attempt.
    connect: Callable[[], MacConnector]
    staging_root: Path
    output_root: Path
    enabled: bool = False
    clock: Callable[[], float] = time.monotonic
    # The worker re-reads an acknowledged receipt while the Mac renders (about 41 s or more).
    # Bounded: afterwards the attempt stays held for startup recovery or an explicit recheck.
    receipt_wait_seconds: float = 900.0
    receipt_poll_seconds: float = 5.0
    # Held for one dispatch or read pass, so an owner release never lands in the middle of one.
    busy: threading.Lock = field(default_factory=threading.Lock, compare=False)
    # Job id -> one plain line on why the last pass could not collect it. For the desk to show.
    holds: dict[str, str] = field(default_factory=dict, compare=False)

    def _hold(self, job_id: str, line: str) -> None:
        self.holds[job_id] = line
        logger.warning("Serial attempt %s: %s", job_id, line)

    def preview(self) -> SerialPreview:
        if self.enabled is not True:
            raise AttemptConflict("Mac pilot disabled")
        return build_preview(self.builder, self.staging_root, self.approval)

    def accepts(self, record: NormalizedJobRecord) -> bool:
        return (
            self.enabled is True
            and chosen_worker(record) == TARGET
            and record.extra_metadata.get(CONSENT_KEY) == consent(self.approval, record.job_id)
            and ("serial_synthetic_mac", TARGET) in accepted_warning_keys(record.extra_metadata)
        )

    def authorizes(self, preview: SerialPreview, record: NormalizedJobRecord) -> bool:
        return type(preview) is SerialPreview and preview.record is record and self.accepts(record)

    def queue_preview(
        self, service: JobService, preview: SerialPreview, *, confirmed: bool
    ) -> list[str]:
        if confirmed is not True or service.job_queue.serial_routes.get(TARGET) is not self:
            raise AttemptConflict("Queue requires the PC pilot summary")
        return service.submit_njrs([preview.record], serial_preview=preview)

    def execute(self, queue: JobQueue, job: Job, stopping: Callable[[], bool]) -> None:
        """The queue invokes run_njr exactly once. A pending attempt has no generic runner result."""
        from src.pipeline.pipeline_runner import PipelineRunResult

        def handler(record: NormalizedJobRecord) -> PipelineRunResult:
            if not self.accepts(record) or stopping():
                raise MacLinkHold("Mac pilot unavailable")
            service = SerialAttemptService(
                queue.repository, authorized_target_id=TARGET, enabled=True
            )
            snapshot = read_binding_snapshot(queue.repository, job.job_id)
            identity, graph = fixture_payload(snapshot, job.job_id, uuid4().hex, TARGET)
            if (
                snapshot_fingerprint(snapshot_envelope(record.job_id, record.to_dict()))
                != identity.njr_fingerprint
            ):
                raise AttemptConflict("Runner record differs from durable admission")
            forward = connector
            link = SerialMacLink(
                service, identity, self.approval, forward, enabled=True, clock=self.clock
            )
            # Refuse here, before any attempt exists: the job then fails plainly, or waits for a Mac
            # that cannot be reached, instead of holding the slot as a PREPARED attempt.
            link.preflight()
            if stopping():
                raise MacLinkHold("Dispatch fenced")
            service.begin(identity)
            with queue._transition_lock:
                refresh_serial_projection(queue)
            link.dispatch(forward, graph, PREPARED, stopping=stopping)
            self.recover(queue, job.job_id, stopping, link=link)
            row = queue.repository.get_job_model(job.job_id)
            if row is None or row.status == JobStatus.RUNNING:
                raise MacLinkHold("Awaiting exact Mac evidence")
            return PipelineRunResult(
                row.job_id,
                row.status == JobStatus.COMPLETED,
                row.error_message,
                (row.result or {}).get("artifacts", []),
                [],
            )

        if job._normalized_record is None:
            raise AttemptConflict("Missing frozen pilot job")
        # The runner's token type differs from run_njr's annotation; the serial branch never uses it.
        token = cast(Any, job._cancel_token)
        with closing(self.connect()) as connector:
            self.pipeline.run_njr(job._normalized_record, token, serial_handler=handler)

    def recover(
        self,
        queue: JobQueue,
        job_id: str,
        stopping: Callable[[], bool],
        *,
        link: SerialMacLink | None = None,
    ) -> None:
        """One bounded evidence pass. No reservation, submission or local runtime transition."""
        self.holds.pop(job_id, None)
        service = SerialAttemptService(queue.repository, authorized_target_id=TARGET, enabled=True)
        attempt = service.recovery(job_id).attempt
        ack = attempt.acknowledgement
        if not ack or stopping():
            return
        row = queue.repository.get_job_model(job_id)
        if (
            row is None
            or row._normalized_record is None
            or not self.accepts(row._normalized_record)
        ):
            raise MacLinkHold("Original Mac approval required")
        identity = attempt.identity
        if link is None:
            with closing(self.connect()) as forward:
                fresh = SerialMacLink(
                    service, identity, self.approval, forward, enabled=True, clock=self.clock
                )
                self.recover(queue, job_id, stopping, link=fresh)
            return
        contract = PilotResultContract(ack, fixture_output_prefix(job_id, identity.attempt_id))
        try:
            collector = SerialResultCollector(
                contract, staging_root=self.staging_root, output_root=self.output_root
            )
        except (OSError, ValueError):
            self._hold(job_id, _FOLDERS_REFUSED)
            raise
        adapters = SerialRecoveryAdapters(TARGET, link, collector, enabled=True)
        # Resolve a failed receipt or an existing validated publication first.
        reconcile_serial_attempts(queue, adapters)
        current = service.recovery(job_id).attempt
        if current.state != AttemptState.RECEIPT_READY or stopping():
            return
        if current.receipt is None or current.receipt.outcome.value != "succeeded":
            return
        if attempt.receipt is not None and link.read_receipt(ack) != current.receipt:
            raise MacLinkHold("Pinned receipt unavailable")
        evidence = link.frame_evidence()
        try:
            collector.collect(current, current.receipt, evidence, link)
        except (MacLinkHold, PublicationProbeUnavailable):
            raise
        except (OSError, RuntimeError, ValueError, TypeError, LookupError, AttributeError) as exc:
            self._hold(job_id, _collect_refusal(exc))
            raise
        reconcile_serial_attempts(queue, adapters)


def awaiting_receipt(queue: JobQueue, job_id: str) -> bool:
    """True while an attempt still needs an answer that a read can bring. Read-only."""
    try:
        attempt = read_attempt(queue.repository, job_id)
        route = attempt_route(queue, job_id)
    except (AttemptConflict, OSError, TypeError, ValueError, sqlite3.Error):
        return False
    if route is None or job_id in getattr(route, "refused", ()):
        return False
    if attempt.state == AttemptState.DISPATCH_UNKNOWN:
        return getattr(route, "finds_lost_send", False) is True
    return attempt.acknowledgement is not None and attempt.state in (
        AttemptState.ACKNOWLEDGED,
        AttemptState.RECEIPT_READY,
    )


def _concerns(record: object, target: str | None) -> bool:
    """A job that names no readable target may be anybody's, so it concerns both routes."""
    return target is None or chosen_worker(record) in (target, UNREADABLE, "")


def _held_record(queue: JobQueue, job_id: str) -> object:
    """``None`` when the row itself cannot be read; the job then concerns both routes."""
    try:
        return getattr(queue.get_job(job_id), "_normalized_record", None)
    except (AttemptConflict, TypeError, ValueError, sqlite3.Error):
        return None


def held_mac_jobs(queue: JobQueue, target: str | None = None) -> list[str]:
    """Jobs with an unfinished attempt, all of them or those of one route. Projection only."""
    return sorted(
        job_id
        for job_id in queue._serial_attempt_ids
        if _concerns(_held_record(queue, job_id), target)
    )


def open_mac_jobs(queue: JobQueue, target: str | None = None) -> list[str]:
    """Queued or unfinished Mac jobs. They are tied to the approval values they were queued with."""
    found = set(held_mac_jobs(queue, target))
    for job in queue.list_jobs():
        record = job._normalized_record
        if (
            job.status in (JobStatus.QUEUED, JobStatus.RUNNING)
            and chosen_worker(record)
            and _concerns(record, target)
        ):
            found.add(job.job_id)
    return sorted(found)


def unreadable_mac_job(queue: JobQueue, job_id: str) -> bool:
    """An open Mac job whose stored attempt nobody can read. Only its own, second confirmation releases it."""
    try:
        read_attempt(queue.repository, job_id)
    except AttemptConflict:
        return owns_serial_attempt(queue.repository, job_id)
    return False


def release_mac_job(
    queue: JobQueue, job_id: str, *, confirmed: bool, unreadable: bool = False
) -> None:
    """The owner checked the Mac: record the attempt as failed and free the queue. No Mac contact.

    ``unreadable`` is the second confirmation, for a record that cannot be read. It releases no other."""
    if confirmed is not True:
        raise AttemptConflict("Release needs the owner's confirmation")
    damaged = unreadable_mac_job(queue, job_id)
    if damaged is not (unreadable is True):
        raise AttemptConflict(
            UNREADABLE_QUESTION if damaged else "This job has changed. Look at it again."
        )
    route = None if damaged else attempt_route(queue, job_id)
    busy = route.busy if route is not None else threading.Lock()
    if not busy.acquire(blocking=False):
        raise AttemptConflict("StableNew is talking to the Mac right now. Try again in a moment.")
    try:
        with queue.repository.defer_emissions(), queue._transition_lock:
            if damaged:
                release_unreadable(queue.repository, job_id)
                logger.warning("Mac job %s released by the owner without a readable record", job_id)
            else:
                release_attempt(queue.repository, read_attempt(queue.repository, job_id))
            refresh_serial_projection(queue)
    finally:
        busy.release()
    queue._notify_state_listeners()


def _waits_for_mac(
    queue: JobQueue, job: Job, pilot: SerialRoute, exc: Exception, stopping: Callable[[], bool]
) -> bool:
    """An unreachable Mac and nothing sent: the job waits in the queue. A pressed Cancel still ends it."""
    if not isinstance(exc, MacUnreachable):
        queue.serial_routes.answered(pilot.target_id)
        return False
    try:
        closing = queue.is_dispatch_fenced()
        # The pause starts first, so nothing can claim the job again before it is set.
        pause = queue.serial_routes.wait(pilot.target_id)
        if not return_unsent(queue, job.job_id, wait=closing or not stopping()):
            return False
    except (AttemptConflict, OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
        logger.exception("Mac job %s could not go back to waiting", job.job_id)
        return False
    pilot.holds.pop(job.job_id, None)
    logger.warning(
        "Mac job %s waits: the Mac cannot be reached, nothing was sent. Next look in %.0f s",
        job.job_id,
        pause,
    )
    return True


def settle_serial(
    queue: JobQueue, job: Job, stopping: Callable[[], bool], *, recovery: bool = False
) -> None:
    """Contain errors at the ownership boundary. Never feed them to local retry or outage policy."""
    pilot: SerialRoute | None = None
    try:
        # A new send follows the job's own choice, a read the attempt that was sent. No other route stands in.
        pilot = (
            attempt_route(queue, job.job_id)
            if recovery
            else queue.serial_routes.for_record(job._normalized_record)
        )
        if pilot is None or pilot.enabled is not True:
            raise AttemptConflict("Pilot disabled")
        with pilot.busy:
            try:
                if recovery:
                    pilot.recover(queue, job.job_id, stopping)
                else:
                    pilot.execute(queue, job, stopping)
                queue.serial_routes.answered(pilot.target_id)
            except PublicationProbeUnavailable:
                if not isinstance(pilot, SerialPilot):
                    raise
                pilot._hold(
                    job.job_id,
                    "StableNew needs FFprobe to check the clip on this PC. Restore FFprobe, "
                    "then press 'Check again'.",
                )
    except (
        OSError,
        RuntimeError,
        ValueError,
        TypeError,
        EOFError,
        LookupError,
        AttributeError,
        sqlite3.Error,
    ) as exc:
        if not recovery and pilot is not None:
            if _waits_for_mac(queue, job, pilot, exc, stopping):
                return
        if not recovery and left_for_close(queue, job):
            return
        # Do not include remote text, paths or payloads in the log or History.
        if not recovery and not owns_serial_attempt(queue.repository, job.job_id):
            queue.publish_result(
                job.job_id,
                status=JobStatus.FAILED,
                result={"success": False},
                stage_checkpoints=[],
                error_message=getattr(pilot, "holds", {}).get(job.job_id)
                or "Mac pilot unavailable before dispatch",
            )
        else:
            logger.warning("Serial attempt %s remains held for reconciliation", job.job_id)
    finally:
        with queue._transition_lock:
            refresh_serial_projection(queue)
        queue._notify_state_listeners()
