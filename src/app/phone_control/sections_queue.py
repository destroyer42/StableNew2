"""PHONE-CONTROL P8 (CTL-QUEUE): the ``queue`` catalog section (design 5.1 and W9).

A bounded, read-only snapshot of the one job queue and its history: what runs (or is still stopping), the first
``QUEUED_SHOWN`` waiting jobs in the order they will be claimed with how many wait in all, and the last finished or
failed jobs. It reads ``JobService.job_queue`` and its repository and changes nothing. No path and no prompt text
crosses: a job is shown by its pack or kind, its stages and its checkpoint's file name.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import PureWindowsPath
from typing import Any

from src.app.phone_control import mac_hold, two_slots
from src.app.phone_control.plan import ControlContext, Section
from src.app.review_gateway_protocol import parse_timestamp, scrub_text, utc_now, utc_text
from src.app.site_phone_queue import PHONE_SUBMISSION
from src.controller.engine_failure_brake import engine_hold_info
from src.controller.job_service_outage import stray_engine
from src.gui.view_contracts.job_summary_contract import (
    estimate_job,
    format_estimate,
    size_and_amount,
)
from src.gui.view_contracts.queue_chip_state import queue_chip_of
from src.pipeline.job_models_v2 import NormalizedJobRecord, SourceKind, WorkloadKind
from src.queue.job_model import Job, JobPriority, JobStatus
from src.queue.serial_attempt import chosen_worker, pc_first, worker_of_job, worker_words
from src.utils import review_gateway_flags as gateway_flags
from src.utils.snapshot_builder_v2 import normalized_job_from_snapshot
from src.video.after_clip import step_warnings_of
from src.video.comfy_progress import phase_of_detail

#: Design 5.1: the section holds this many of each; the counts say how many there are.
QUEUED_SHOWN = 50
FINISHED_SHOWN = 20
#: Looked at this often while a phone asked for something within ``PHONE_SEEN_WITHIN``, else every ``QUIET_EVERY``.
#: Under the sync worker's five-second cycle, so no cycle is skipped. An unchanged snapshot is not sent again.
BUILD_EVERY = 4.0
#: PHONE-BATCH PB-5: the gateway part that takes ``batch_cancel`` in the queue section (its health feature).
BATCH_CANCEL_FEATURE = gateway_flags.QUEUE_BATCH
#: POISON-HOLD: the gateway part that takes ``held: "runtime"`` and ``held_reason`` (and ``pc_status`` state "held").
RUNTIME_HOLD_FEATURE = gateway_flags.QUEUE_RUNTIME_HOLD
#: IG-5: the gateway part that takes ``batches`` and ``hold_all_batches`` in the queue section and ``hold`` and
#: ``resume`` on a ``{"batch": id}`` target of ``queue_op``.
INBOX_FEATURE = gateway_flags.QUEUE_INBOX
#: PHONE-IDLE-BATCH-OK: the gateway takes ``can_approve`` and ``can_cancel`` on a batch and the two ops behind them.
INBOX_DECIDE_FEATURE = gateway_flags.QUEUE_INBOX_DECIDE
#: VIDEO-BACKEND-HOLD-RECHECK: the gateway part that takes ``held: "video"`` (with ``held_reason``) and the ``try_again``
#: queue op. An older gateway is sent ``held: "gpu"``, the line it knows.
VIDEO_HOLD_FEATURE = gateway_flags.QUEUE_VIDEO_HOLD
#: OOM-FIRST-AID: the gateway part that takes ``stray`` and the ``stop_stray`` op.
STRAY_FEATURE = gateway_flags.QUEUE_STRAY_STOP
#: PHONE-QUEUE-REORDER: the gateway part that takes ``moves``, ``chip`` and each waiting job's ``time`` in the queue
#: section. ``moves`` says that this PC takes the ``move_up``, ``move_down`` and ``move_back`` queue ops.
ORDER_FEATURE = gateway_flags.QUEUE_ORDER
#: FARM-6A: the gateway part that takes ``mac_hold`` and the ``mac_check`` and ``mac_release`` queue ops.
MAC_HOLD_FEATURE = gateway_flags.QUEUE_MAC_HOLD
#: FARM-2A-4: the gateway part that takes ``running_jobs``, every running job with its worker, beside ``running``.
RUNNING_JOBS_FEATURE = gateway_flags.QUEUE_RUNNING_JOBS
#: FARM-2B-3: the gateway part that takes ``two_slots`` and the ``two_slots_on`` and ``two_slots_off`` queue ops.
TWO_SLOTS_FEATURE = gateway_flags.QUEUE_TWO_SLOTS
#: The gateway part that takes ``pause_note``: who paused the queue and since when.
PAUSE_NOTE_FEATURE = gateway_flags.QUEUE_PAUSE_NOTE
#: The most rows ``running_jobs`` may hold (the schema's limit).
RUNNING_SHOWN = 8
PHONE_SEEN_WITHIN = timedelta(minutes=10)
QUIET_EVERY = timedelta(seconds=60)

_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LABEL_LIMIT = 120
_DETAIL_LIMIT = 160
_STAGE_LIMIT = 60
_REASON_LIMIT = 300
_PAUSED_BY_LIMIT = 80
_TIME_LIMIT = 40
_CHIP_LIMIT = 80
#: Idle-GPU inbox batches shown on the phone; more than this many waiting for one idle PC is not a normal day.
BATCHES_SHOWN = 20
_INBOX_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_STAGE_NAMES = {
    "txt2img": "New image",
    "img2img": "Rework",
    "adetailer": "ADetailer fix",
    "upscale": "Upscale",
    "animatediff": "Clip",
    "svd_native": "Clip",
    "video_workflow": "Clip",
    "movie_assembly": "Movie",
    "train_lora": "Training",
}


def _words(value: str, limit: int) -> str:
    """Display text: paths cut to their last part, and no slash at all (the schema refuses them)."""

    return scrub_text(value, limit).replace("/", "-").replace("\\", "-")


def _stage_name(stage: str) -> str:
    return _STAGE_NAMES.get(stage, stage)


def record_of(snapshot: Mapping[str, Any] | None) -> NormalizedJobRecord | None:
    """The stored job record, or ``None`` when it cannot be read (the job is then shown by kind only)."""

    try:
        return normalized_job_from_snapshot(snapshot) if snapshot else None
    except Exception:  # noqa: BLE001 - one unreadable old snapshot must not hide the queue
        return None


def _live_record(job: Job) -> NormalizedJobRecord | None:
    return getattr(job, "_normalized_record", None) or record_of(job.snapshot)


def describe(record: NormalizedJobRecord | None) -> tuple[str, str]:
    """``(label, detail)``: what the job is, then its stages and checkpoint."""

    if record is None:
        return "A job", ""
    stages = [_stage_name(str(stage)) for stage in record.stage_chain_labels]
    kind = record.source.kind
    if kind is SourceKind.PROMPT_PACK and record.prompt_pack_name:
        label = f"Pack “{record.prompt_pack_name}” · row {record.prompt_pack_row_index + 1}"
        if (record.variant_total or 0) > 1:
            label += f" · {record.variant_index + 1} of {record.variant_total}"
    elif record.workload_kind is WorkloadKind.VIDEO:
        label = "Clip"
    elif record.workload_kind is WorkloadKind.TRAINING:
        label = "Training"
    elif kind is SourceKind.LEARNING:
        label = "Learning test"
    else:
        label = " + ".join(stages) or "A job"
    model = PureWindowsPath(str(record.base_model or "")).name
    # QUEUE-JOB-DETAILS: the same size and amount words as the PC Queue row (a clip's checkpoint is empty)
    path = " → ".join(stages)
    detail = " · ".join(
        part
        for part in (
            worker_words(chosen_worker(record)),
            "" if path == label else path,  # a clip is not "Clip · Clip"
            model,
            size_and_amount(record),
        )
        if part
    )
    return _words(label, _LABEL_LIMIT) or "A job", _words(detail, _DETAIL_LIMIT)


def from_phone(record: NormalizedJobRecord | None) -> bool:
    metadata = getattr(getattr(record, "provenance", None), "metadata", None)
    return isinstance(metadata, Mapping) and PHONE_SUBMISSION in metadata


def running_rows(service: Any, ordered: list[Job]) -> list[tuple[Job, bool]]:
    """Every running job as ``(job, stopping)``, this PC's first.

    A cancelled job the runner still holds is still using its computer: it is "stopping"."""

    listed = {job.job_id for job in ordered}
    # A QUEUED job the runner still references was returned to the queue (it is already a queued row, and runs
    # nothing); a CANCELLED one that is also listed as waiting is stale. Neither is a running row.
    stopping = [
        job
        for job in getattr(service.runner, "running_jobs", list)()
        if job.status is JobStatus.CANCELLED and job.job_id not in listed
    ]
    running = [job for job in ordered if job.status is JobStatus.RUNNING]
    ending = {job.job_id for job in stopping}
    return [(job, job.job_id in ending) for job in pc_first([*running, *stopping])]


def running_job(service: Any, ordered: list[Job]) -> tuple[Job | None, bool]:
    """The first of ``running_rows``, for what can show or stop only one job."""

    return next(iter(running_rows(service, ordered)), (None, False))


def _entry(job_id: str, record: NormalizedJobRecord | None) -> dict[str, Any]:
    label, detail = describe(record)
    return {"job": job_id, "label": label, "detail": detail, "phone": from_phone(record)}


def _moment(value: datetime) -> str:
    """The queue's times are naive UTC."""

    return utc_text(value if value.tzinfo else value.replace(tzinfo=UTC))


def _pause_note(queue: Any) -> dict[str, str] | None:
    """Who paused the queue and since when, where the queue knows both."""

    info = getattr(queue, "pause_info", None)
    note = info() if callable(info) else None
    if not isinstance(note, dict):
        return None
    by = _words(str(note.get("by", "")), _PAUSED_BY_LIMIT)
    try:
        since = datetime.fromisoformat(str(note.get("since", "")))
    except ValueError:
        return None
    return {"by": by, "since": _moment(since)} if by else None


def _running_entry(app: Any, job: Job, stopping: bool) -> dict[str, Any]:
    entry = {**_entry(job.job_id, _live_record(job)), "stopping": stopping}
    if job.started_at is not None:
        entry["started_at"] = _moment(job.started_at)
    status = getattr(getattr(app, "app_state", None), "runtime_status", None)
    if status is not None and getattr(status, "job_id", None) == job.job_id and not stopping:
        if stage := _running_stage(status):
            entry["stage"] = _words(stage, _STAGE_LIMIT)
    return entry


def _running_stage(status: Any) -> str:
    """The running job's one line: a video job's phase, step and ETA, and a chain's stage."""

    chain = status.total_stages > 1
    position = f"stage {status.stage_index + 1} of {status.total_stages}" if chain else ""
    phase = phase_of_detail(getattr(status, "stage_detail", None))
    if phase is None:
        # Only for a chain: the one stage of a single-stage job is already in its detail.
        return (
            f"{_stage_name(status.current_stage)} · {position}"
            if status.current_stage and chain
            else ""
        )
    eta = getattr(status, "eta_seconds", None)
    left = f"~{status.get_eta_display()} left" if eta is not None and eta >= 0 else ""
    return " · ".join(part for part in (phase.replace("/", " of "), left, position) if part)


def _held(queue: Any, *, runtime: bool = False, video: bool = False) -> str:
    """Why waiting jobs are not starting, beside the owner's own pause."""

    if queue.is_dispatch_fenced():
        return "closing"
    if queue.is_gpu_quarantined():
        summary = queue.dispatch_summary()
        if summary.get("held_gpu_loss", 0) > 0 or not summary.get("queued", 0):
            return "gpu"  # not while every waiting job is the Mac's
    # Only while a waiting job is held by it: a WebUI-only runtime hold lets video run, as the WebUI hold does.
    if queue.is_admission_held() and queue.dispatch_summary().get("held_admission", 0) > 0:
        # An older gateway knows no runtime hold; "stopped after a fault, look at it there" is its nearest line.
        # It is also the line for the video backend hold, until the gateway lists queue_video_hold (``video``): that
        # one is no GPU fault, and the phone can release it ("Try again"). Any other until-restart hold stays "gpu".
        if (queue.admission_hold_info() or {}).get("until_restart"):
            return "video" if video and engine_hold_info(queue) is not None else "gpu"
        return "runtime" if runtime else "gpu"
    # BUG-FORGE-WAIT: only while a waiting job needs Forge. Video and Comfy jobs run through the hold, and an empty
    # queue waits for nothing.
    if queue.is_webui_held() and queue.dispatch_summary().get("held_webui", 0) > 0:
        return "backend"
    if queue.is_update_held():
        return "update"
    return ""


def inbox_controls(app: Any) -> Any:
    """The idle-batch inbox's rows and commands (IG-4), or ``None`` while the inbox is off (the default)."""

    return getattr(getattr(app, "batch_inbox_panel", None), "controls", None)


def inbox_batches(controls: Any, decide: bool = False) -> tuple[list[dict[str, Any]], bool] | None:
    """``(batches, hold_all)`` from the same snapshot the desktop Queue panel draws, or ``None`` when it cannot be read.

    No path, prompt or file name crosses: a batch is its id, label and reason (from the batch file's own text), its
    state and the job counts."""

    try:
        snapshot = controls.snapshot()
    except Exception:  # noqa: BLE001 - an unreadable inbox must not hide the queue
        return None
    shown: list[dict[str, Any]] = []
    for row in snapshot.rows:
        if not _INBOX_ID.fullmatch(row.batch_id) or len(shown) >= BATCHES_SHOWN:
            continue
        entry: dict[str, Any] = {
            "id": row.batch_id,
            "label": _words(row.label, _LABEL_LIMIT) or row.batch_id,
            "reason": _words(row.reason, _REASON_LIMIT),
            "state": row.state,
            "held": bool(row.held),
            "can_hold": bool(row.can_hold),
            "can_resume": bool(row.can_resume),
            "intents": int(row.intent_count),
        }
        if decide:
            entry["can_approve"] = bool(row.can_approve)
            entry["can_cancel"] = bool(row.can_cancel)
        if row.detail:
            entry["detail"] = _words(row.detail, _DETAIL_LIMIT)
        if row.waiting is not None:
            entry["counts"] = {
                name: int(getattr(row, name) or 0)
                for name in ("waiting", "running", "done", "failed", "cancelled", "not_admitted")
            }
        shown.append(entry)
    return shown, bool(snapshot.hold_all)


def queue_section(
    app: Any,
    *,
    batch: bool = False,
    runtime: bool = False,
    inbox: bool = False,
    video: bool = False,
    order: bool = False,
    decide: bool = False,
    stray: bool = False,
    mac: bool = False,
    workers: bool = False,
    slots: bool = False,
    pause: bool = False,
) -> Section | None:
    """The snapshot now, or ``None`` when the application has no job service.

    ``batch`` (PB-5): the gateway takes ``batch_cancel``, which says this PC cancels the waiting jobs of a batch.
    ``runtime``: the gateway shows a runtime admission hold and its reason.
    ``inbox`` (IG-5): the gateway takes ``batches``; added only while the idle-batch inbox is on.
    ``video``: the gateway shows ``held: "video"`` (ComfyUI did not start, GPU looks fine) and offers Try again.
    ``order``: the gateway takes the queue chip's words, a time for each waiting job and ``moves``.
    ``decide``: the gateway takes a batch's ``can_approve`` and ``can_cancel``.
    ``stray``: the gateway takes the leftover engine named beside a memory hold.
    ``mac`` (FARM-6A): the gateway shows the open Mac job and offers Check again and the release.
    ``workers`` (FARM-2A-4): the gateway takes ``running_jobs``, every running job with the computer it runs on.
    ``slots`` (FARM-2B-3): the gateway shows the setting for one job on each computer, and why it cannot be on.
    ``pause``: the gateway shows who paused the queue and since when."""

    service = getattr(app, "job_service", None)  # read through: it may be replaced
    if service is None:
        return None
    queue = service.job_queue
    ordered = queue.list_active_jobs_ordered()
    rows = running_rows(service, ordered)
    running_ids = {job.job_id for job, _ in rows}
    waiting = [
        job
        for job in ordered
        if job.status is JobStatus.QUEUED
        and job.job_id not in running_ids
        and _JOB_ID.fullmatch(job.job_id)
    ]
    stats = getattr(app, "duration_stats_service", None)
    queued = []
    for job in waiting[:QUEUED_SHOWN]:
        record = _live_record(job)
        row = {**_entry(job.job_id, record), "priority": JobPriority(job.priority).name.lower()}
        if note := mac_hold.row_note(queue, job):  # first, so that a long detail cannot cut it off
            row["detail"] = _words(" · ".join(filter(None, (note, row["detail"]))), _DETAIL_LIMIT)
        if order:
            # The PC Queue row's own words: "time unknown" without history, never a guess.
            row["time"] = _words(format_estimate(estimate_job(stats, record)), _TIME_LIMIT)
        queued.append(row)
    finished = []
    for found in queue.repository.list_recent_jobs(
        statuses={JobStatus.COMPLETED, JobStatus.FAILED}, limit=FINISHED_SHOWN
    ):
        if not _JOB_ID.fullmatch(found.job_id):
            continue
        entry = {
            **_entry(found.job_id, record_of(found.snapshot)),
            "status": found.status.value,
        }
        # VIDEO-POSTPROCESS-FAIL: a step that failed after the clip was written, in the PC history's own words.
        if noted := step_warnings_of(found.result):
            entry["detail"] = _words(" ".join(("Warning:", *noted, entry["detail"])), _DETAIL_LIMIT)
        entry["at"] = _moment(found.completed_at or found.created_at)
        finished.append(entry)
    finished.sort(key=lambda entry: entry["at"], reverse=True)
    body: dict[str, Any] = {
        "paused": bool(queue.is_paused()),
        "held": _held(queue, runtime=runtime, video=video),
        "running": None,
        "queued": queued,
        "queued_total": len(waiting),
        "finished": finished,
    }
    if rows and _JOB_ID.fullmatch(rows[0][0].job_id):
        body["running"] = _running_entry(app, *rows[0])
    if workers:
        body["running_jobs"] = [
            {**_running_entry(app, job, stopping), "worker": worker_of_job(job)}
            for job, stopping in rows
            if _JOB_ID.fullmatch(job.job_id)
        ][:RUNNING_SHOWN]
    if slots:
        body["two_slots"] = two_slots.state_of(queue)
    if pause and (paused_by := _pause_note(queue)):
        body["pause_note"] = paused_by
    if batch:
        body["batch_cancel"] = True
    if order:
        body["moves"] = True
        if (state := getattr(app, "app_state", None)) is not None:
            chip = queue_chip_of(state, stats, clock=False)
            body["chip"] = {
                "state": _words(chip.line1, _TIME_LIMIT),
                "left": _words(chip.line2, _CHIP_LIMIT),
            }
    if body["held"] in ("runtime", "video"):
        hold = queue.admission_hold_info() or {}
        reason = str(hold.get("reason") or "")
        if body["held"] == "video":
            shown = engine_hold_info(queue) or {}
            reason = f"{shown.get('reason') or reason}. {shown.get('remedy') or ''}"
        body["held_reason"] = _words(reason, _REASON_LIMIT)
        if stray and body["held"] == "video" and (left := stray_engine(service)) is not None:
            body["stray"] = _words(left.label, _DETAIL_LIMIT)
    if inbox and (controls := inbox_controls(app)) is not None:
        found = inbox_batches(controls, decide)
        if found is not None:
            body["batches"], body["hold_all_batches"] = found
    if mac and (hold := mac_hold.open_hold(queue)) and _JOB_ID.fullmatch(hold.job_id):
        body["mac_hold"] = {
            "job": hold.job_id,
            "reason": _words(mac_hold.reason_of(app, queue, hold), _REASON_LIMIT),
            "since": _moment(hold.since),
            "late": bool(hold.late),
            "unreadable": hold.unreadable,
        }
    return Section("queue", body, len(waiting) > len(queued))


class QueueSectionSource:
    """What the sync worker calls: the snapshot, less often while no phone has been there for a while."""

    def __init__(
        self,
        context: ControlContext,
        clock: Callable[[], datetime] = utc_now,
        *,
        batch: bool = False,
        runtime: bool = False,
        inbox: bool = False,
        video: bool = False,
        order: bool = False,
        decide: bool = False,
        stray: bool = False,
        mac: bool = False,
        workers: bool = False,
        slots: bool = False,
        pause: bool = False,
    ) -> None:
        self._context = context
        self._batch = batch
        self._runtime = runtime
        self._inbox = inbox
        self._video = video
        self._order = order
        self._decide = decide
        self._stray = stray
        self._mac = mac
        self._workers = workers
        self._slots = slots
        self._pause = pause
        self._clock = clock
        self._built: datetime | None = None

    def _phone_about(self, now: datetime) -> bool:
        ledger = self._context.ledger
        if ledger is None:
            return False
        seen = [device.last_seen_at for device in ledger.devices() if not device.revoked]
        return any(at and now - parse_timestamp(at) <= PHONE_SEEN_WITHIN for at in seen)

    def __call__(self) -> tuple[Section, ...]:
        now = self._clock()
        if (
            self._built is not None
            and now - self._built < QUIET_EVERY
            and not self._phone_about(now)
        ):
            return ()
        section = queue_section(
            self._context.app,
            batch=self._batch,
            runtime=self._runtime,
            inbox=self._inbox,
            video=self._video,
            order=self._order,
            decide=self._decide,
            stray=self._stray,
            mac=self._mac,
            workers=self._workers,
            slots=self._slots,
            pause=self._pause,
        )
        if section is None:
            return ()
        self._built = now
        return (section,)


__all__ = [
    "BATCH_CANCEL_FEATURE",
    "BATCHES_SHOWN",
    "INBOX_DECIDE_FEATURE",
    "INBOX_FEATURE",
    "MAC_HOLD_FEATURE",
    "ORDER_FEATURE",
    "RUNNING_JOBS_FEATURE",
    "RUNTIME_HOLD_FEATURE",
    "STRAY_FEATURE",
    "PAUSE_NOTE_FEATURE",
    "TWO_SLOTS_FEATURE",
    "VIDEO_HOLD_FEATURE",
    "BUILD_EVERY",
    "QUEUED_SHOWN",
    "QueueSectionSource",
    "describe",
    "from_phone",
    "inbox_batches",
    "inbox_controls",
    "queue_section",
    "record_of",
    "running_job",
    "running_rows",
]
