"""The picture route in the queue's one serial slot (MAC-PROMPTPACK-IMAGE, package 3).

It shares the worker, the slot, the attempt record and the owner's release with the video pilot, and the
two are never on together. Nothing in the app builds it yet: there is no setting and no SSH connector.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, cast
from uuid import uuid4

from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.job_model import Job, JobStatus
from src.queue.serial_attempt import (
    IMAGE_TARGET,
    AttemptConflict,
    AttemptReceipt,
    AttemptState,
    ReceiptOutcome,
)
from src.queue.serial_attempt_repository import read_binding_snapshot
from src.queue.serial_attempt_runtime import (
    SerialRecoveryAdapters,
    SerialRoute,
    reconcile_serial_attempts,
    refresh_serial_projection,
)
from src.services.mac_image_consent import (
    MacImageApproval,
    MacImagePreview,
    bind_mac_image,
    build_mac_image_preview,
    consented,
    registry_sha256,
)
from src.services.mac_image_link import MacImageConnector, MacImageLink
from src.services.serial_attempt_service import SerialAttemptService
from src.utils.njr_identity import snapshot_envelope, snapshot_fingerprint
from src.video.serial_mac_forward import MacLinkHold

if TYPE_CHECKING:
    from src.controller.job_service import JobService
    from src.pipeline.pipeline_runner import PipelineRunner, PipelineRunResult
    from src.queue.job_queue import JobQueue

_NOT_FOUND = (
    "The Mac does not know this picture. That does not prove it was never sent, so StableNew does not send "
    "it again. Look at ComfyUI on the Mac before you release the job."
)
_NOT_COLLECTED = "The picture is finished on the Mac. This version cannot bring it back yet."


class _NoCollection:
    """Until the collector exists, a finished picture keeps the job held and never reaches History."""

    def read_validated_publication(self, receipt: AttemptReceipt) -> dict[str, Any] | None:
        return None


@dataclass(frozen=True, slots=True)
class MacImageRoute(SerialRoute):
    """Trusted dependencies only. Never discovers a target and never uses this PC's ComfyUI."""

    target_id: ClassVar[str] = IMAGE_TARGET
    finds_lost_send: ClassVar[bool] = True

    pipeline: PipelineRunner
    approval: MacImageApproval
    # A fresh connection for every send and every read pass. Only ``execute`` sends.
    connect: Callable[[], MacImageConnector]
    enabled: bool = False
    model_sha256: Callable[[str], str | None] = registry_sha256
    clock: Callable[[], float] = time.monotonic
    receipt_wait_seconds: float = 900.0
    receipt_poll_seconds: float = 5.0
    busy: threading.Lock = field(default_factory=threading.Lock, compare=False)
    holds: dict[str, str] = field(default_factory=dict, compare=False)

    def preview(self, record: NormalizedJobRecord) -> MacImagePreview:
        if self.enabled is not True:
            raise AttemptConflict("The Mac picture route is switched off")
        return build_mac_image_preview(record, self.approval, self.model_sha256)

    def accepts(self, record: NormalizedJobRecord) -> bool:
        return self.enabled is True and consented(record, self.approval)

    def authorizes(self, preview: object, record: NormalizedJobRecord) -> bool:
        return (
            type(preview) is MacImagePreview and preview.record is record and self.accepts(record)
        )

    def queue_preview(
        self, service: JobService, preview: MacImagePreview, *, confirmed: bool
    ) -> list[str]:
        if confirmed is not True or service.job_queue.serial_pilot is not self:
            raise AttemptConflict("Queue requires the Mac picture summary")
        return service.submit_njrs([preview.record], serial_preview=preview)

    def _service(self, queue: JobQueue) -> SerialAttemptService:
        return SerialAttemptService(
            queue.repository, authorized_target_id=IMAGE_TARGET, enabled=True
        )

    def execute(self, queue: JobQueue, job: Job, stopping: Callable[[], bool]) -> None:
        """The queue worker's one run of this job, through ``run_njr``."""
        from src.pipeline.pipeline_runner import PipelineRunResult

        def handler(record: NormalizedJobRecord) -> PipelineRunResult:
            if not self.accepts(record) or stopping():
                raise MacLinkHold("Mac picture route unavailable")
            service = self._service(queue)
            snapshot = read_binding_snapshot(queue.repository, job.job_id)
            request = bind_mac_image(snapshot, job.job_id, uuid4().hex)
            if (
                snapshot_fingerprint(snapshot_envelope(record.job_id, record.to_dict()))
                != request.identity.njr_fingerprint
            ):
                raise AttemptConflict("Runner record differs from durable admission")
            link = MacImageLink(service, request, self.approval, connector, clock=self.clock)
            # A Mac that cannot take the job fails it plainly here, before any attempt exists.
            link.preflight()
            if stopping():
                raise MacLinkHold("Dispatch fenced")
            service.begin(request.identity)
            with queue._transition_lock:
                refresh_serial_projection(queue)
            link.dispatch(stopping=stopping)
            self._read(queue, job.job_id, stopping, link)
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

        self.holds.pop(job.job_id, None)
        if job._normalized_record is None:
            raise AttemptConflict("Missing frozen Mac picture job")
        # The runner's token type differs from run_njr's annotation; the serial branch never uses it.
        token = cast(Any, job._cancel_token)
        try:
            with closing(self.connect()) as connector:
                self.pipeline.run_njr(job._normalized_record, token, serial_handler=handler)
        except AttemptConflict as exc:
            # Our own fixed words, never the Mac's. The queue shows them if nothing was sent.
            self.holds.setdefault(job.job_id, f"Mac picture: {exc}")
            raise

    def recover(self, queue: JobQueue, job_id: str, stopping: Callable[[], bool]) -> None:
        """One read pass for a sent picture, also after a lost answer or a restart. Never sends."""
        self.holds.pop(job_id, None)
        service = self._service(queue)
        attempt = service.recovery(job_id).attempt
        if attempt.state not in (
            AttemptState.DISPATCH_UNKNOWN,
            AttemptState.ACKNOWLEDGED,
            AttemptState.RECEIPT_READY,
        ):
            return
        row = queue.repository.get_job_model(job_id)
        if (
            stopping()
            or row is None
            or row._normalized_record is None
            or not self.accepts(row._normalized_record)
        ):
            raise MacLinkHold("Original Mac approval required")
        request = bind_mac_image(
            read_binding_snapshot(queue.repository, job_id), job_id, attempt.identity.attempt_id
        )
        with closing(self.connect()) as connector:
            link = MacImageLink(service, request, self.approval, connector, clock=self.clock)
            if attempt.state == AttemptState.DISPATCH_UNKNOWN and not link.find_lost_send():
                self.holds[job_id] = _NOT_FOUND
                return
            self._read(queue, job_id, stopping, link)

    def _read(
        self, queue: JobQueue, job_id: str, stopping: Callable[[], bool], link: MacImageLink
    ) -> None:
        if stopping():
            return
        adapters = SerialRecoveryAdapters(IMAGE_TARGET, link, _NoCollection(), enabled=True)
        reconcile_serial_attempts(queue, adapters)
        attempt = self._service(queue).recovery(job_id).attempt
        if (
            attempt.state == AttemptState.RECEIPT_READY
            and attempt.receipt is not None
            and attempt.receipt.outcome == ReceiptOutcome.SUCCEEDED
        ):
            self.holds[job_id] = _NOT_COLLECTED
