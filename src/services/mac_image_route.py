"""The picture route in the queue's one serial slot (MAC-PROMPTPACK-IMAGE).

It shares the worker, the slot, the attempt record and the owner's release with the video pilot. Both may be
on: the job's own choice names one. ``mac_image_desk`` builds it, only while the setting ``mac_image`` is on.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, cast
from uuid import uuid4

from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.queue.job_model import Job, JobStatus
from src.queue.mac_return import closes_own_way
from src.queue.serial_attempt import (
    IMAGE_TARGET,
    AttemptAcknowledgement,
    AttemptConflict,
    AttemptReceipt,
    AttemptState,
    ReceiptOutcome,
    SerialAttempt,
)
from src.queue.serial_attempt_repository import read_binding_snapshot, release_attempt
from src.queue.serial_attempt_runtime import (
    SerialRecoveryAdapters,
    SerialRoute,
    reconcile_serial_attempts,
    refresh_serial_projection,
)
from src.services.mac_image_collector import MacPictureCollector
from src.services.mac_image_consent import (
    MacImageApproval,
    MacImagePreview,
    bind_mac_image,
    build_mac_image_preview,
    consented,
    registry_sha256,
)
from src.services.mac_image_link import MacImageConnector, MacImageLink
from src.services.mac_image_request import MacImageRefusal, MacImageRequest
from src.services.serial_attempt_service import ReceiptReader, SerialAttemptService
from src.utils.njr_identity import snapshot_envelope, snapshot_fingerprint
from src.video.serial_mac_forward import MacLinkHold, MacUnreachable

if TYPE_CHECKING:
    from src.controller.job_service import JobService
    from src.pipeline.pipeline_runner import PipelineRunner, PipelineRunResult
    from src.queue.job_queue import JobQueue

_NOT_FOUND = (
    "The Mac does not know this picture. That does not prove it was never sent, so StableNew does not send "
    "it again. Look at ComfyUI on the Mac before you release the job."
)
_NO_ANSWER = (
    "StableNew sent this picture to the Mac but got no clear answer, so it does not know yet whether the Mac "
    "has it. It asks the Mac about it and never sends it again."
)
_NOT_SENT = "Mac picture: {reason}. Nothing was sent to the Mac. You can queue the picture again."
_NOT_SAVED = (
    "The picture could not be saved on this PC. Check the free space and that StableNew may write in the "
    "output folder, then press 'Check again'."
)
_REFUSED = (
    "Mac picture: {reason}. It was not added to History and is not sent again. Press 'Check again' once; if "
    "this stays, look at ComfyUI on the Mac before you release the job."
)


class _NoMac:
    """For the pass that looks on this PC first."""

    def read_receipt(self, acknowledgement: AttemptAcknowledgement) -> AttemptReceipt | None:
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
    refused: set[str] = field(default_factory=set, compare=False)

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
        if confirmed is not True or service.job_queue.serial_routes.get(IMAGE_TARGET) is not self:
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
            # Where the picture will go is settled first, so a folder problem never follows a send.
            collector = self._collector(queue, request)
            # A Mac that cannot take the job fails it plainly here, before any attempt exists. One that
            # cannot be reached lets it wait.
            link.preflight()
            if stopping():
                raise MacLinkHold("Dispatch fenced")
            service.begin(request.identity)
            with queue._transition_lock:
                refresh_serial_projection(queue)
            try:
                link.dispatch(stopping=stopping)
            except AttemptConflict as exc:
                if isinstance(exc, MacUnreachable) and self._unsent(queue, job.job_id):
                    raise  # the job goes back to waiting
                if queue.is_dispatch_fenced() and closes_own_way(queue, job):
                    raise  # the application closes: what was not sent goes back too
                if not self._end_unsent(queue, job.job_id, str(exc).rstrip(".")):
                    self.holds[job.job_id] = _NO_ANSWER
                    raise
                return PipelineRunResult(job.job_id, False, _NOT_SENT.format(reason=exc), [], [])
            self._read(queue, job.job_id, stopping, link, collector)
            row = queue.repository.get_job_model(job.job_id)
            if row is None or row.status == JobStatus.RUNNING:
                raise MacLinkHold("The Mac is still working on it")
            return PipelineRunResult(
                row.job_id,
                row.status == JobStatus.COMPLETED,
                row.error_message,
                (row.result or {}).get("variants", []),
                [],
            )

        self.holds.pop(job.job_id, None)
        self.refused.discard(job.job_id)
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
        self.refused.discard(job_id)
        service = self._service(queue)
        attempt = service.recovery(job_id).attempt
        if self._end_unsent(queue, job_id, "StableNew stopped before the send"):
            return
        if attempt.state == AttemptState.DISPATCH_UNKNOWN:
            self.holds[job_id] = _NO_ANSWER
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
        with self._explained(job_id):
            collector = self._collector(queue, request)
            if attempt.state == AttemptState.RECEIPT_READY:
                # Saved before a stop, or failed on the Mac: this PC can finish it without the Mac.
                attempt = self._reconcile(queue, job_id, _NoMac(), collector)
                if attempt.state != AttemptState.RECEIPT_READY or attempt.receipt is None:
                    return
                collector.read_validated_publication(attempt.receipt)  # a wrong file ends it here
        with closing(self.connect()) as connector:
            link = MacImageLink(service, request, self.approval, connector, clock=self.clock)
            if attempt.state == AttemptState.DISPATCH_UNKNOWN and not link.find_lost_send():
                self.holds[job_id] = _NOT_FOUND
                return
            self.holds.pop(job_id, None)
            self._read(queue, job_id, stopping, link, collector)

    def _unsent(self, queue: JobQueue, job_id: str) -> bool:
        return self._service(queue).recovery(job_id).attempt.state == AttemptState.PREPARED

    def _end_unsent(self, queue: JobQueue, job_id: str, reason: str) -> bool:
        """End a prepared attempt as a plain failure. The durable send mark always comes before the send, so
        an attempt without it was never sent. The revision fence refuses if it changed meanwhile."""
        attempt = self._service(queue).recovery(job_id).attempt
        if attempt.state != AttemptState.PREPARED:
            return False
        with queue.repository.defer_emissions(), queue._transition_lock:
            release_attempt(
                queue.repository, attempt, error_message=_NOT_SENT.format(reason=reason)
            )
            refresh_serial_projection(queue)
        return True

    def _collector(self, queue: JobQueue, request: MacImageRequest) -> MacPictureCollector:
        row = queue.repository.get_job_model(request.identity.job_id)
        if row is None or row._normalized_record is None:
            raise AttemptConflict("Missing frozen Mac picture job")
        return MacPictureCollector(self.pipeline, row._normalized_record, request, row.started_at)

    def _reconcile(
        self,
        queue: JobQueue,
        job_id: str,
        receipts: ReceiptReader,
        collector: MacPictureCollector,
    ) -> SerialAttempt:
        """The queue's own fenced pass. It alone writes the attempt and History."""
        reconcile_serial_attempts(
            queue, SerialRecoveryAdapters(IMAGE_TARGET, receipts, collector, enabled=True)
        )
        return self._service(queue).recovery(job_id).attempt

    def _read(
        self,
        queue: JobQueue,
        job_id: str,
        stopping: Callable[[], bool],
        link: MacImageLink,
        collector: MacPictureCollector,
    ) -> None:
        if stopping():
            return
        with self._explained(job_id):
            attempt = self._reconcile(queue, job_id, link, collector)
            if link.refusal is not None:
                raise link.refusal
            receipt = attempt.receipt
            if (
                attempt.state != AttemptState.RECEIPT_READY
                or receipt is None
                or receipt.outcome != ReceiptOutcome.SUCCEEDED
                or stopping()
            ):
                return
            # What is already here is checked before anything is fetched. A wrong file is never replaced.
            if collector.read_validated_publication(receipt) is None:
                collector.publish(receipt, *link.fetch_picture(receipt))
            self._reconcile(queue, job_id, link, collector)

    @contextmanager
    def _explained(self, job_id: str) -> Iterator[None]:
        """Our own words for a refusal or a disk error, also after a send."""
        try:
            yield
        except MacImageRefusal as exc:
            self._refuse(job_id, _REFUSED.format(reason=str(exc).rstrip(".")))
            raise
        except OSError:
            self._refuse(job_id, _NOT_SAVED)
            raise

    def _refuse(self, job_id: str, line: str) -> None:
        """Waiting cannot mend this, so the queue stops asking until the owner checks again."""
        self.holds[job_id] = line
        self.refused.add(job_id)
