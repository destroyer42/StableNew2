"""PHONE-CONTROL P8 (CTL-QUEUE): the ``queue_op`` control (design 5.3 and W9; owner decision Q8).

One operation on the one queue, each through the call the desktop already uses; nothing here is a second queue path:

* ``cancel`` of the running job: ``AppController.on_cancel_current_job``, the top-bar Stop. The prepare answers
  ``result.queue_op.ask`` so that the phone asks first;
* ``cancel`` of a waiting job: ``job_service_queue_batch.remove_queued_jobs`` (``JobQueue.remove_many``), which
  never touches a job that has started;
* ``run_next``: ``AppController.move_queue_job_to_front``, the desktop's move to the front of the job's own
  priority. No priority changes, nothing passes higher-priority work and the running job is not stopped;
* ``move_up``, ``move_down`` and ``move_back`` (PHONE-QUEUE-REORDER): the Queue panel's Up, Down and Back buttons,
  through the same controller calls; like ``run_next`` they stay within the job's own priority;
* ``retry`` of a failed job: a Replay (``compile_replay_intent``), admitted by ``GatewayActions`` like every phone
  job, through ``admit_phone_records`` into ``JobService.submit_njrs``;
* ``pause`` and ``resume``: ``AppController.on_pause_queue_v2`` and ``on_resume_queue_v2``;
* ``cancel`` of a batch (PHONE-BATCH PB-5, ``target.batch``): every job of that batch that is still waiting, through
  the same ``remove_queued_jobs``. A job that has started is never touched;
* ``hold``, ``resume``, ``inbox_approve`` and ``inbox_cancel`` of an idle-GPU inbox batch (IG-5 and
  PHONE-IDLE-BATCH-OK, ``target.batch`` is the inbox batch id): ``BatchInboxControls.run``, the call the desktop Queue
  panel's Hold, Resume, OK and Cancel buttons make. The phone shows Approve and Cancel first and sends the confirm only
  when the owner presses the button.

Prepare and confirm only (there is no offline queue step). The summary's identity holds the state the operation
depends on, so a job that started between the two steps gives a new summary instead of being stopped unasked. An
operation applied twice finds that state gone and does nothing more.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import Future
from typing import Any

from src.app.phone_control import mac_hold
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    SectionSource,
)
from src.app.phone_control.sections_queue import (
    BATCH_CANCEL_FEATURE,
    BUILD_EVERY,
    INBOX_DECIDE_FEATURE,
    INBOX_FEATURE,
    MAC_HOLD_FEATURE,
    ORDER_FEATURE,
    RUNNING_JOBS_FEATURE,
    RUNTIME_HOLD_FEATURE,
    STRAY_FEATURE,
    VIDEO_HOLD_FEATURE,
    QueueSectionSource,
    _words,
    describe,
    inbox_controls,
    record_of,
    running_job,
    running_rows,
)
from src.app.review_gateway_protocol import ControlRequest
from src.controller.batch_operations_service import BatchOperationsService
from src.controller.engine_failure_brake import engine_hold_info
from src.controller.job_service_outage import (
    stop_stray_engine,
    stray_engine,
    try_video_backend_again,
)
from src.controller.job_service_queue_batch import remove_queued_jobs
from src.controller.pipeline_controller_services.history_handoff_service import (
    HistoryHandoffService,
)
from src.controller.pipeline_controller_services.upscaler_admission import missing_upscaler_message
from src.controller.video_backend_hold import TRIED
from src.image_backends.model_policy_warnings import shown_model_warnings
from src.pipeline.job_models_v2 import WorkloadKind
from src.pipeline.phone_settings_provenance import read_phone_batch
from src.pipeline.replay_njr_compiler import ReplayIntent, compile_replay_intent
from src.queue.batch_membership import BatchKey, BatchKind, resolve_batch_membership
from src.queue.batch_projection import snapshot_metadata
from src.queue.job_model import Job, JobStatus
from src.queue.serial_attempt_runtime import MAC_JOB_WAY_OUT, is_mac_attempt, mac_picture_words
from src.utils.stray_engine_process import GONE, STOPPED

#: Operations on one job (``target.job``) and on the whole queue (an empty target).
JOB_OPS = frozenset({"cancel", "run_next", "retry", "move_up", "move_down", "move_back"})
#: PHONE-QUEUE-REORDER: the desktop call of each move, its title and what it says. Front is ``run_next``.
MOVES: Mapping[str, tuple[str, str, str]] = {
    "move_up": ("move_queue_job_up", "Move up", "It moves one place up."),
    "move_down": ("move_queue_job_down", "Move down", "It moves one place down."),
    "move_back": (
        "move_queue_job_to_back",
        "Move to the back",
        "It moves behind the other waiting jobs of its priority.",
    ),
}
QUEUE_OPS = frozenset({"pause", "resume"})
#: IG-5: operations on one idle-GPU inbox batch (``target.batch``); ``resume`` with no target stays the queue's own.
#: The inbox ops and the ``BatchInboxControls.run`` action each makes.
DECIDE_OPS: Mapping[str, str] = {"inbox_approve": "approve", "inbox_cancel": "cancel"}
INBOX_OPS = frozenset({"hold", "resume", *DECIDE_OPS})
#: VIDEO-BACKEND-HOLD-RECHECK: release the video-backend hold; the whole queue's, so no target.
#: OOM-FIRST-AID: ``stop_stray`` stops the leftover engine named beside a memory hold.
HOLD_OPS = frozenset({"try_again", "stop_stray"})
#: FARM-6A: the open Mac job's two actions, and the second confirmation of its release.
MAC_OPS = mac_hold.MAC_OPS
#: How long the sync thread waits for the window to take an operation.
UI_TIMEOUT_SECONDS = 8.0
REMOVE_REASON = "removed from the phone"
#: How many past jobs are read to count a batch's finished ones (a bounded, read-only look at the history).
BATCH_HISTORY_SCAN = 5000


def _on_ui(app: Any, call: Callable[[], None]) -> None:
    """Run a controller call on the GUI thread, where the desktop makes it, and wait for it.

    A call the GUI has not started in time is withdrawn, so it never runs after the phone was told it did not.
    """

    future: Future[None] = Future()

    def run() -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            if getattr(app, "_is_shutting_down", False):
                raise ActionRefused("app_shutting_down")
            call()
            future.set_result(None)
        except Exception as error:  # noqa: BLE001 - handed to the waiting sync thread
            future.set_exception(error)

    app._ui_dispatch(run)
    try:
        future.result(timeout=UI_TIMEOUT_SECONDS)
    except TimeoutError as error:
        if future.cancel():
            raise ActionRefused("app_busy") from error
        future.result()  # it is running now: its outcome is the answer


def _change(
    op: str,
    title: str,
    lines: tuple[str, ...],
    state: tuple[str, ...],
    apply: Callable[[], Mapping[str, Any] | None],
    *,
    ask: bool = False,
    result: Mapping[str, Any] | None = None,
) -> CompiledAction:
    """An operation that queues nothing."""

    def applied(_receipt_id: str) -> Mapping[str, Any]:
        return apply() or {}

    return CompiledAction(
        (),
        lines,
        (),
        ("queue_op", op, *state),
        reprocess=False,
        kind="followup",
        title=title,
        apply=applied,
        result={"ask": True} if ask else result,
    )


def _label(job: Job) -> str:
    return describe(getattr(job, "_normalized_record", None) or record_of(job.snapshot))[0]


def _waiting(service: Any) -> list[Job]:
    return [
        job
        for job in service.job_queue.list_active_jobs_ordered()
        if job.status is JobStatus.QUEUED
    ]


def _pause(app: Any, service: Any, op: str) -> CompiledAction:
    pausing = op == "pause"
    queue = service.job_queue
    if queue.is_paused() == pausing:
        raise ActionRefused("no_change")

    def apply() -> None:
        _on_ui(app, app.on_pause_queue_v2 if pausing else app.on_resume_queue_v2)
        if queue.is_paused() != pausing:
            raise ActionRefused("operation_unsupported")

    if pausing:
        lines: tuple[str, ...] = (
            "The running job finishes. Nothing new starts until the queue is resumed.",
        )
    elif service.auto_run_enabled:
        lines = ("Waiting jobs start again.",)
    else:
        lines = ("The queue is resumed. Auto-run is off on the PC, so jobs are started there.",)
    title = "Pause the queue" if pausing else "Resume the queue"
    return _change(op, title, lines, (str(pausing),), apply)


def _try_again(service: Any) -> CompiledAction:
    """Release the ComfyUI or repeated-failure hold: the same call as the PC's Try again button."""

    held = engine_hold_info(service.job_queue)
    if held is None:
        # A GPU quarantine outranks the hold (and is released on the PC, in Readiness); no hold: nothing to try.
        raise ActionRefused("no_change")

    def apply() -> None:
        if try_video_backend_again(service) != TRIED:
            raise ActionRefused("no_change")

    lines = (
        f"Waiting jobs may use {held['engine']} again, one at a time.",
        f"If {held['engine']} still fails, its jobs are held again and nothing is lost.",
    )
    return _change("try_again", f"Try {held['engine']} again", lines, ("video",), apply)


def _stop_stray(service: Any) -> CompiledAction:
    """Stop the leftover engine beside a memory hold: the same call as the PC's Stop it button."""

    stray = stray_engine(service) if engine_hold_info(service.job_queue) is not None else None
    if stray is None:
        raise ActionRefused("choice_unavailable")

    def apply() -> None:
        outcome = stop_stray_engine(service, stray)
        if outcome != STOPPED:
            raise ActionRefused(
                "choice_unavailable" if outcome == GONE else "operation_unsupported"
            )

    lines = (
        f"{stray.engine} of an earlier StableNew, process {stray.pid}, {stray.pc_mib} MB PC memory.",
        "The StableNew that started it no longer runs. Waiting jobs stay in the queue.",
    )
    state = (str(stray.pid), str(stray.created))
    return _change("stop_stray", "Stop the leftover engine", lines, state, apply)


def _mac_op(app: Any, service: Any, op: str, job_id: str) -> CompiledAction:
    """FARM-6A: Check again or Release, as the Mac pilot window does it. Neither cancels anything on the Mac."""

    queue = service.job_queue
    hold = mac_hold.open_hold(queue, job_id)
    if hold is None:
        raise ActionRefused("choice_unavailable")  # it has ended or was released
    second = op == "mac_release_unreadable"
    unreadable = mac_hold.is_unreadable(queue, job_id)
    if second and not unreadable:
        raise ActionRefused("operation_unsupported")

    def apply() -> None:
        try:
            if op == "mac_check":
                mac_hold.check_again(app, queue, job_id)
            else:
                mac_hold.release(queue, job_id, unreadable=second)
        except mac_hold.MacHoldRefused as error:
            gone = mac_hold.open_hold(queue, job_id) is None
            raise ActionRefused(
                "choice_unavailable" if gone else "operation_unsupported"
            ) from error

    lines: tuple[str, ...] = ("The PC looks at the Mac once more. Nothing is sent again.",)
    title = "Check again"
    if op != "mac_check":
        title = "Release a job with an unreadable record" if second else "Release this Mac job"
        lines = mac_hold.questions(app, queue, hold, second=second)
    return _change(op, title, lines, (job_id, str(unreadable)), apply)


def _mac_cancel(job: Job, words: str) -> CompiledAction:
    """Cancel cannot stop a job on the Mac: say so and what to press, and change nothing."""

    def refuse() -> None:
        raise ActionRefused("operation_unsupported")

    lines = (
        _label(job),
        "It was handed to the Mac, and the PC cannot stop it there.",
        *((words,) if words else ()),
        f"To end it, on the PC: {MAC_JOB_WAY_OUT}.",
    )
    return _change(
        "cancel",
        "This job cannot be cancelled here",
        lines,
        (job.job_id, "mac"),
        refuse,
        ask=True,
    )


def _cancel(app: Any, service: Any, job_id: str) -> CompiledAction:
    rows = running_rows(service, service.job_queue.list_active_jobs_ordered())
    running, stopping = next((row for row in rows if row[0].job_id == job_id), (None, False))
    if running is not None:
        if stopping:
            raise ActionRefused("no_change")  # already cancelled; the backend is still stopping
        if is_mac_attempt(service.job_queue, job_id):
            return _mac_cancel(running, mac_picture_words(service.job_queue, job_id))
        if running is not rows[0][0]:
            # The PC's Cancel would stop the first running job instead.
            raise ActionRefused("choice_unavailable")

        def stop() -> None:
            current, held = running_job(service, service.job_queue.list_active_jobs_ordered())
            # Cancel stops the first running job, so it is made only while this job is that one.
            if current is None or held or current.job_id != job_id:
                raise ActionRefused("choice_unavailable")
            app.on_cancel_current_job()

        return _change(
            "cancel",
            "Cancel the running job?",
            (_label(running), "It is stopped now. What it has not finished is lost."),
            (job_id, "running"),
            lambda: _on_ui(app, stop),
            ask=True,
        )
    job = next((job for job in _waiting(service) if job.job_id == job_id), None)
    if job is None:
        raise ActionRefused("choice_unavailable")

    def remove() -> None:
        outcome = remove_queued_jobs(service, [job_id], REMOVE_REASON)
        if job_id not in outcome.removed:
            # It started in the meantime (cancelling it then asks first) or it is gone.
            raise ActionRefused(
                "operation_unsupported" if job_id in outcome.running else "choice_unavailable"
            )

    return _change(
        "cancel",
        "Cancel a waiting job",
        (_label(job), "It has not started. It is removed from the queue."),
        (job_id, "waiting"),
        remove,
    )


def _batches_of(job: Job) -> set[str]:
    """The ids of the batches a job belongs to, read from its immutable snapshot: a Review or Video Workflow batch (the
    one History shows) and a phone batch (a Tweak prompt group). A job whose identifiers contradict is in none."""

    metadata = snapshot_metadata(job.snapshot)
    found: set[str] = set()
    resolution = resolve_batch_membership(metadata)
    if resolution.is_member and resolution.membership is not None:
        found.add(resolution.membership.key.batch_id)
    phone = read_phone_batch(metadata)
    if phone is not None:
        found.add(phone[0])
    return found


def _finished_of(service: Any, batch_id: str) -> int | None:
    """How many jobs of the batch are no longer waiting or running, where History knows the batch (a Review or Video
    Workflow batch); ``None`` when it does not (a regenerated Tweak prompt has no History batch) or cannot be read."""

    try:
        catalog = (
            BatchOperationsService(job_service=service, max_candidates=BATCH_HISTORY_SCAN)
            .refresh()
            .catalog
        )
    except Exception:  # noqa: BLE001 - a count the phone can do without
        return None
    counts = [
        found.counts
        for kind in (BatchKind.REVIEW, BatchKind.VIDEO_WORKFLOW)
        if (found := catalog.get(BatchKey(kind, batch_id))) is not None
    ]
    if not counts:
        return None
    return sum(one.completed + one.failed + one.cancelled for one in counts)


def _cancel_batch(service: Any, batch_id: str) -> CompiledAction:
    """PB-5: the waiting jobs of one batch. The summary's identity holds the ids that are waiting, so a job that
    started between the two steps gives a new summary instead of being cut unasked."""

    members = [
        job for job in service.job_queue.list_active_jobs_ordered() if batch_id in _batches_of(job)
    ]
    waiting = [job for job in members if job.status is JobStatus.QUEUED]
    running = [job for job in members if job.status is JobStatus.RUNNING]
    if not members:
        raise ActionRefused("choice_unavailable")  # finished, or not a batch of this queue
    if not waiting:
        raise ActionRefused("no_change")
    finished = _finished_of(service, batch_id)
    counts = {"waiting": len(waiting), "running": len(running)}
    shown = {**counts, **({} if finished is None else {"done": finished})}
    ids = [job.job_id for job in waiting]

    def remove() -> Mapping[str, Any]:
        outcome = remove_queued_jobs(service, ids, REMOVE_REASON)
        if not outcome.removed:
            raise ActionRefused(
                "operation_unsupported" if outcome.running else "choice_unavailable"
            )
        return {
            "batch": {
                "waiting": len(ids) - len(outcome.removed),
                "running": len(running) + len(outcome.running),
                "removed": len(outcome.removed),
            }
        }

    passed = f"{len(running)} running" + ("" if finished is None else f", {finished} finished")
    return _change(
        "cancel",
        "Cancel the waiting jobs of this batch",
        (
            f"{len(waiting)} waiting {'job is' if len(waiting) == 1 else 'jobs are'} removed from the queue.",
            f"Not touched: {passed}. A job that has started keeps running.",
        ),
        ("batch", batch_id, *sorted(ids)),
        remove,
        result={"batch": shown},
    )


def _inbox_row(controls: Any, batch_id: str) -> Any:
    try:
        rows = controls.snapshot().rows
    except Exception:  # noqa: BLE001 - an unreadable inbox is "no such batch" to the phone
        rows = ()
    return next((row for row in rows if row.batch_id == batch_id), None)


def _run_inbox(controls: Any, action: str, batch_id: str) -> None:
    outcome = controls.run(action, batch_id)
    if not outcome.ok:
        raise ActionRefused(
            "operation_unsupported"
            if _inbox_row(controls, batch_id) is not None
            else "choice_unavailable"
        )


def _decide_batch(controls: Any, row: Any, op: str) -> CompiledAction:
    """PHONE-IDLE-BATCH-OK: the panel's OK or Cancel of one batch, offered only where the panel offers it.

    The summary names the batch and how many jobs are concerned. Its identity holds those counts and the warnings, so
    a batch that moved on between the two steps is shown again instead of being decided on the old figures."""

    action = DECIDE_OPS[op]
    if not (row.can_approve if action == "approve" else row.can_cancel):
        raise ActionRefused("no_change")  # not waiting for an OK, or cancelled already
    batch_id = row.batch_id
    label = _words(row.label, 120) or batch_id
    detail = _words(row.detail, 160)
    if row.waiting is None:
        count = int(row.intent_count)
        jobs = f"{count} item{'' if count == 1 else 's'} (jobs not planned yet)"
    else:
        count = int(row.waiting) + int(row.not_admitted or 0)
        jobs = f"{count} job{'' if count == 1 else 's'} still to run"
    lines: list[str] = [label, f"This batch has {jobs}."]
    if action == "approve":
        title = "Approve this batch"
        if detail:
            lines.append(f"Approving accepts its warnings: {detail}.")
        lines.append(
            "It stays held until you resume it."
            if row.held
            else "The PC queues it and runs it when it has nothing else to do."
        )
    else:
        title = "Cancel this batch"
        lines.append("None of them will run.")
        if row.running:
            lines.append("The job that is running finishes; stop it separately.")
        lines.append("This cannot be undone.")
    state = (row.waiting, row.running, row.not_admitted, row.intent_count, detail, row.held)
    return _change(
        op,
        title,
        tuple(lines),
        ("inbox", batch_id, *map(str, state)),
        lambda: _run_inbox(controls, action, batch_id),
    )


def _inbox_batch(controls: Any, op: str, batch_id: str) -> CompiledAction:
    """IG-5: Hold, Resume, Approve or Cancel of one inbox batch, refused as the Queue panel's own buttons are not offered it.

    The summary's identity holds whether the batch is held now, so a batch held or resumed between the two steps
    gives a new summary instead of being flipped back unasked."""

    if (
        controls is None
    ):  # no inbox on this PC (older, or the setting is off): nothing to hold or resume
        raise ActionRefused("operation_unsupported")
    row = _inbox_row(controls, batch_id)
    if row is None:
        raise ActionRefused("choice_unavailable")
    if op in DECIDE_OPS:
        return _decide_batch(controls, row, op)
    holding = op == "hold"
    if not (row.can_hold if holding else row.can_resume):
        # Held already, or resumed already: nothing to do. Anything else (Hold all batches is on, the batch is
        # waiting for an OK) is not offered from the phone.
        raise ActionRefused("no_change" if bool(row.held) == holding else "operation_unsupported")

    label = _words(row.label, 120) or batch_id
    lines: tuple[str, ...]
    if holding:
        title = "Hold this batch"
        lines = (
            label,
            "Its waiting jobs stay in the queue but do not start until you resume it.",
            "A job that has started finishes.",
        )
    else:
        title = "Resume this batch"
        lines = (label, "Its waiting jobs can start again, when the PC has nothing else to do.")
    return _change(
        op,
        title,
        lines,
        ("inbox", batch_id, str(bool(row.held))),
        lambda: _run_inbox(controls, op, batch_id),
    )


def _run_next(app: Any, service: Any, job_id: str) -> CompiledAction:
    def level_front() -> bool:
        waiting = _waiting(service)
        job = next((job for job in waiting if job.job_id == job_id), None)
        if job is None:
            return False
        return next(other for other in waiting if other.priority == job.priority) is job

    job = next((job for job in _waiting(service) if job.job_id == job_id), None)
    if job is None:
        raise ActionRefused("choice_unavailable")
    if level_front():
        raise ActionRefused("no_change")

    def move() -> None:
        if not app.move_queue_job_to_front(job_id) and not level_front():
            raise ActionRefused("choice_unavailable")

    return _change(
        "run_next",
        "Run next",
        (
            _label(job),
            "It moves ahead of the other waiting jobs of its priority.",
            "The running job is not stopped, and higher-priority jobs (touch-ups) still run first.",
        ),
        (job_id,),
        lambda: _on_ui(app, move),
    )


def _move(app: Any, service: Any, op: str, job_id: str) -> CompiledAction:
    """Up, Down or Back, as the Queue panel does it: within the waiting jobs of the job's own priority."""

    call, title, line = MOVES[op]

    def place() -> tuple[Job, bool]:
        """The waiting job, and whether it is already at that end of its priority."""

        waiting = _waiting(service)
        job = next((job for job in waiting if job.job_id == job_id), None)
        if job is None:
            raise ActionRefused("choice_unavailable")  # started, finished or removed
        level = [other for other in waiting if other.priority == job.priority]
        return job, level[0 if op == "move_up" else -1] is job

    job, at_end = place()
    if at_end:
        raise ActionRefused("no_change")

    def move() -> None:
        if not getattr(app, call)(job_id) and not place()[1]:
            raise ActionRefused("operation_unsupported")

    return _change(
        op,
        title,
        (_label(job), line, "The running job is not stopped."),
        (job_id,),
        lambda: _on_ui(app, move),
    )


def _retry(service: Any, job_id: str, app_state: Any) -> CompiledAction:
    entry = service.job_queue.repository.get_job(job_id)
    if entry is None:
        raise ActionRefused("choice_unavailable")
    if entry.status is not JobStatus.FAILED:
        raise ActionRefused("operation_unsupported")
    source = HistoryHandoffService().hydrate_njr_from_snapshot(entry.snapshot)
    if source is None:
        raise ActionRefused("provenance_unverified")
    replay = compile_replay_intent(ReplayIntent(source))
    if missing_upscaler_message((replay,), app_state):
        raise ActionRefused("choice_unavailable")  # a queue_op receipt has no field for words
    return CompiledAction(
        (replay,),
        (describe(source)[0], "Queues a fresh copy of the failed job. The failed one stays."),
        tuple(shown_model_warnings(source)),
        ("queue_op", "retry", job_id),
        reprocess=False,
        kind="video" if replay.workload_kind is WorkloadKind.VIDEO else "followup",
        title="Retry the failed job",
    )


class QueueOpHandler(ControlHandler):
    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Any, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        op = request.params.get("op")
        job_id = request.target.get("job", "")
        batch_id = request.target.get("batch", "")
        if (
            not isinstance(op, str)
            or op not in JOB_OPS | QUEUE_OPS | INBOX_OPS | HOLD_OPS | MAC_OPS
        ):
            raise ActionRefused("operation_unsupported")
        if op in HOLD_OPS:
            if job_id or batch_id:
                raise ActionRefused("operation_unsupported")
            service = getattr(context.app, "job_service", None)
            if service is None:
                raise ActionRefused("app_busy")
            return _try_again(service) if op == "try_again" else _stop_stray(service)
        if batch_id:
            offered = job_id == "" and (op == "cancel" or op in INBOX_OPS)
        else:
            offered = op != "hold" and (op in JOB_OPS | MAC_OPS) == bool(job_id)
        if not offered:
            raise ActionRefused("operation_unsupported")
        app = context.app
        service = getattr(app, "job_service", None)  # read through: it may be replaced
        if service is None:
            raise ActionRefused("app_busy")
        if batch_id and op in INBOX_OPS:
            return _inbox_batch(inbox_controls(app), op, str(batch_id))
        if op in QUEUE_OPS:
            return _pause(app, service, op)
        if batch_id:
            return _cancel_batch(service, str(batch_id))
        if op in MAC_OPS:
            return _mac_op(app, service, op, str(job_id))
        if op == "cancel":
            return _cancel(app, service, str(job_id))
        if op == "run_next":
            return _run_next(app, service, str(job_id))
        if op in MOVES:
            return _move(app, service, op, str(job_id))
        return _retry(service, str(job_id), getattr(app, "app_state", None))

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        if context.app is None:
            return ()
        # PB-5: a gateway that lists ``queue_batch`` is told this PC cancels a batch's waiting jobs; an older one is
        # sent today's section, which its schema accepts. POISON-HOLD: the same for ``queue_runtime_hold``.
        return (
            SectionSource(QueueSectionSource(context), BUILD_EVERY, without=BATCH_CANCEL_FEATURE),
            SectionSource(
                QueueSectionSource(context, batch=True),
                BUILD_EVERY,
                feature=BATCH_CANCEL_FEATURE,
                without=RUNTIME_HOLD_FEATURE,
            ),
            SectionSource(
                QueueSectionSource(context, batch=True, runtime=True),
                BUILD_EVERY,
                feature=RUNTIME_HOLD_FEATURE,
                without=INBOX_FEATURE,
            ),
            # IG-5: ``batches`` (and Hold and Resume of one) only for a gateway that lists ``queue_inbox``.
            SectionSource(
                QueueSectionSource(context, batch=True, runtime=True, inbox=True),
                BUILD_EVERY,
                feature=INBOX_FEATURE,
                without=VIDEO_HOLD_FEATURE,
            ),
            # VIDEO-BACKEND-HOLD-RECHECK: ``held: "video"`` and the ``try_again`` op, for a gateway that lists it.
            SectionSource(
                QueueSectionSource(context, batch=True, runtime=True, inbox=True, video=True),
                BUILD_EVERY,
                feature=VIDEO_HOLD_FEATURE,
                without=ORDER_FEATURE,
            ),
            # PHONE-QUEUE-REORDER: the chip's words, each job's time and ``moves``, for a gateway that lists them.
            SectionSource(
                QueueSectionSource(
                    context, batch=True, runtime=True, inbox=True, video=True, order=True
                ),
                BUILD_EVERY,
                feature=ORDER_FEATURE,
                without=INBOX_DECIDE_FEATURE,
            ),
            # PHONE-IDLE-BATCH-OK: ``can_approve`` and ``can_cancel`` on a batch, for a gateway that lists it.
            SectionSource(
                QueueSectionSource(
                    context,
                    batch=True,
                    runtime=True,
                    inbox=True,
                    video=True,
                    order=True,
                    decide=True,
                ),
                BUILD_EVERY,
                feature=INBOX_DECIDE_FEATURE,
                without=STRAY_FEATURE,
            ),
            # OOM-FIRST-AID: ``stray`` and the ``stop_stray`` op, for a gateway that lists it.
            SectionSource(
                QueueSectionSource(
                    context,
                    batch=True,
                    runtime=True,
                    inbox=True,
                    video=True,
                    order=True,
                    decide=True,
                    stray=True,
                ),
                BUILD_EVERY,
                feature=STRAY_FEATURE,
                without=MAC_HOLD_FEATURE,
            ),
            # FARM-6A: ``mac_hold`` and the ops behind it, for a gateway that lists it.
            SectionSource(
                QueueSectionSource(
                    context,
                    batch=True,
                    runtime=True,
                    inbox=True,
                    video=True,
                    order=True,
                    decide=True,
                    stray=True,
                    mac=True,
                ),
                BUILD_EVERY,
                feature=MAC_HOLD_FEATURE,
                without=RUNNING_JOBS_FEATURE,
            ),
            # FARM-2A-4: ``running_jobs``, every running job with its computer, for a gateway that lists it.
            SectionSource(
                QueueSectionSource(
                    context,
                    batch=True,
                    runtime=True,
                    inbox=True,
                    video=True,
                    order=True,
                    decide=True,
                    stray=True,
                    mac=True,
                    workers=True,
                ),
                BUILD_EVERY,
                feature=RUNNING_JOBS_FEATURE,
            ),
        )


HANDLER = QueueOpHandler()

__all__ = [
    "HANDLER",
    "HOLD_OPS",
    "INBOX_OPS",
    "JOB_OPS",
    "MAC_OPS",
    "MOVES",
    "QUEUE_OPS",
    "QueueOpHandler",
]
