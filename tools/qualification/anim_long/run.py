"""Submitting the plan's jobs through the canonical queue path, and running them one at a time.

Every job is built by ``VideoWorkflowController`` (a single clip: ``submit_video_workflow_job``; a whole-driver clip:
``submit_whole_driver_job``), so it is an immutable NJR submitted to the ``JobService`` and run from the queue by
``PipelineRunner.run_njr``.  Nothing here starts ComfyUI itself: the backend's own managed runtime does, as for any job,
and the run refuses to start when the StableNew app or another ComfyUI/Forge is running.

``Submitter`` is shared by the offline compile (``--dry-run --compile``: a capturing job service, FFmpeg only) and the
real run (``RunSession``: the harness stack of the other acceptance tools).
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol

from src.video.driver_intent import working_cover
from src.video.follow_clip import source_orientation
from src.video.motion_source_preparation import STATUS_PREPARED
from src.video.video_workflow_njr_builder import PREPARED_MOTION_SOURCE_FIELD
from src.video.whole_driver_plan import driver_frames_at_rate
from src.video.workflow_catalog_wan_animate2 import cache_variant
from tools.qualification.anim_long import joined as joined_mod
from tools.qualification.anim_long.plan import (
    CLIP_FRAMES,
    FPS,
    Job,
)

WAN_ANIMATE2_ID = "wan_animate2_drive_i2v_v1"
BASE_VERSION = "1.4.0"
EXIT_OK, EXIT_REFUSED, EXIT_DEVICE_LOSS, EXIT_PREFLIGHT, EXIT_JOB_FAILED, EXIT_STOPPED = (
    0,
    1,
    2,
    3,
    4,
    5,
)
#: A job (up to four parts, 10 to 14 minutes each) that ran past this is a hang.
JOB_TIMEOUT_MINUTES = 75
RECORD = "run.json"


class SubmitRefused(Exception):
    """A job could not be built (a preparation or admission refusal); the message is the controller's own words."""


def _controls(job: Job) -> dict[str, str]:
    return {name: f"{value:g}" for name, value in job.arm.controls_map().items()}


class Submitter:
    """Builds and submits one job of the plan.  ``job_service`` is the real service or a capturing stand-in."""

    def __init__(self, job_service: Any, output_dir: Path) -> None:
        from src.controller.video_workflow_controller import VideoWorkflowController

        output_dir.mkdir(parents=True, exist_ok=True)
        app = SimpleNamespace(job_service=job_service, output_dir=str(output_dir))
        self.controller = VideoWorkflowController(app_controller=app)

    # -- forms

    def _cover(self, workflow: tuple[str, str], picture: str) -> tuple[int, int] | None:
        record = self.controller.workflow_record(*workflow)
        readiness = record.get("motion_readiness") or {}
        return working_cover(readiness.get("source_preparation"), source_orientation(Path(picture)))

    def _form(self, job: Job, workflow: tuple[str, str], frames: int) -> dict[str, Any]:
        case = job.case
        form = self.controller.build_default_form_state()
        form.update(
            workflow_id=workflow[0],
            workflow_version=workflow[1],
            prompt=case.prompt,
            negative_prompt="",
            seed=str(case.seed),
            frame_count=frames,
            pose_video_path=case.driver,
            operator_controls=_controls(job),
            experimental_opt_in=True,
            interpolation={"enabled": False},
        )
        return form

    @staticmethod
    def _window() -> dict[str, Any]:
        return {"start": 0.0, "end": None, "unit": "seconds", "fps_conversion": "workflow_rate"}

    # -- submission

    def submit(self, job: Job) -> str:
        try:
            return self._submit_whole(job) if job.arm.whole else self._submit_single(job)
        except ValueError as error:
            raise SubmitRefused(str(error)) from error

    def _submit_single(self, job: Job) -> str:
        first = (WAN_ANIMATE2_ID, BASE_VERSION)
        workflow = cache_variant(*first) if job.arm.cache else first
        if workflow is None:
            raise SubmitRefused("the catalog has no pose-cache version of this engine")
        form = self._form(job, workflow, CLIP_FRAMES)
        cover = self._cover(workflow, job.case.picture)
        request = {**self._window(), **({"cover": list(cover)} if cover else {})}
        outcome = self.controller.prepare_motion_source(form, request)
        record = getattr(outcome, "record", None)
        if getattr(outcome, "status", "") != STATUS_PREPARED or not record:
            raise SubmitRefused(
                f"the driver could not be prepared: {getattr(outcome, 'status', '?')}"
            )
        form[PREPARED_MOTION_SOURCE_FIELD] = record
        return str(
            self.controller.submit_video_workflow_job(
                source_image_path=job.case.picture, form_data=form
            )
        )

    def _submit_whole(self, job: Job) -> str:
        case = job.case
        frames = driver_frames_at_rate(case.driver_frames, case.driver_fps, fps=FPS, convert=True)
        plan = self.controller.whole_driver_plan(
            frames or 0, join_blend_frames=job.arm.blend, use_cache=job.arm.cache
        )
        first = plan.segments[0]
        form = self._form(job, (first.workflow_id, first.workflow_version), first.frame_count)
        return str(
            self.controller.submit_whole_driver_job(
                source_image_path=case.picture,
                form_data=form,
                plan=plan,
                start=0.0,
                convert=True,
                cover=self._cover((first.workflow_id, first.workflow_version), case.picture),
            )
        )


# ------------------------------------------------------------------ offline compile


class CapturingJobService:
    """A job service that keeps the NJRs it is given (nothing is queued, run or written to a database)."""

    def __init__(self) -> None:
        self.records: list[Any] = []

    def submit_njrs(self, records: Sequence[Any], policy: Any = None, **_: Any) -> list[str]:
        ids = []
        for record in records:
            self.records.append(record)
            ids.append(f"dry-{len(self.records):03d}")
        return ids


def compile_jobs(jobs: Sequence[Job], workdir: Path) -> list[dict[str, Any]]:
    """Build every job's NJR offline (CPU and FFmpeg only: the drivers are prepared, nothing is queued or run)."""

    service = CapturingJobService()
    submitter = Submitter(service, workdir / "compile_output")
    rows: list[dict[str, Any]] = []
    for job in jobs:
        before = len(service.records)
        try:
            submitter.submit(job)
        except SubmitRefused as error:
            rows.append({"job": job.key, "refused": str(error)})
            continue
        for record in service.records[before:]:
            rows.append({"job": job.key, **njr_summary(record)})
    return rows


def njr_summary(record: Any) -> dict[str, Any]:
    """What a compiled NJR will run: its workflow, length, seed, controls and, for a sequence, its frozen plan."""

    stage = (getattr(record, "config", None) or {}).get("video_workflow") or {}
    plan = stage.get("sequence_metadata") or {}
    segments = plan.get("segments") if isinstance(plan, Mapping) else None
    return {
        "workflow": f"{stage.get('workflow_id')}@{stage.get('workflow_version')}",
        "frame_count": stage.get("frame_count"),
        # numbers only: a text control (the motion prompt) is the subject's words, which stay out of the printed output
        "operator_controls": {
            name: value
            for name, value in (stage.get("operator_controls") or {}).items()
            if isinstance(value, int | float)
        },
        "segments": len(segments) if segments else 1,
        "plan_digest": plan.get("plan_digest") if isinstance(plan, Mapping) else None,
    }


# ------------------------------------------------------------------ the run


class Session(Protocol):
    def submit(self, job: Job) -> str: ...

    def run(self, job_id: str, job: Job) -> dict[str, Any]: ...


def frames_digest(
    path: Path, runner: Callable[[list[str]], bytes] | None = None, ffmpeg: str | None = None
) -> str | None:
    """SHA-256 over every decoded frame's MD5 (FFmpeg ``framemd5``), so two files with the same pictures match even
    when their container bytes differ.  ``None`` when FFmpeg cannot be run."""

    import hashlib

    from src.pipeline.video import resolve_ffmpeg_executable
    from src.video.motion_source_preparation import build_file_md5_command, parse_framemd5

    executable = ffmpeg or resolve_ffmpeg_executable()
    if executable is None:
        return None
    command = build_file_md5_command(executable, path, "rgb24")
    try:
        output = (
            runner(command)
            if runner
            else subprocess.run(command, capture_output=True, check=True, timeout=300).stdout
        )
    except (OSError, subprocess.SubprocessError):
        return None
    digests = parse_framemd5(output)
    if not digests:
        return None
    return hashlib.sha256("\n".join(digests).encode("ascii")).hexdigest()


class RunSession:
    """The real stack: the queue, the job service, the runner and the managed ComfyUI of the other acceptance tools."""

    def __init__(self, workdir: Path, state: Mapping[str, Any]) -> None:
        from tools.acceptance import vid190_queue_recycling_acceptance as harness

        self.harness = harness
        self.workdir = workdir
        self.state = dict(state)
        harness.REPORTS = workdir / "telemetry"
        self.stack = harness._Stack()
        harness._build_stack(self.stack, workdir / "workspace")
        self.submitter = Submitter(self.stack.service, workdir / "workspace" / "output")

    def submit(self, job: Job) -> str:
        return self.submitter.submit(job)

    def run(self, job_id: str, job: Job) -> dict[str, Any]:
        from tools.acceptance.eval_suite_acceptance import PcieWatch

        with PcieWatch() as pcie:
            record = self.harness._run_one(
                self.stack,
                job_id,
                job.key,
                CLIP_FRAMES,
                self.state.get("comfy_base_url"),
            )
        record["pcie"] = pcie.as_dict()
        return record

    def close(self) -> tuple[bool, list[str]]:
        return self.harness._teardown(self.stack)


def ram_used_gb(peaks: Mapping[str, Any], total_gb: float | None) -> float | None:
    low = peaks.get("ram_available_min_gb")
    if total_gb is None or not isinstance(low, int | float) or low <= 0:
        return None
    return round(total_gb - float(low), 2)


def job_record(
    job: Job, job_id: str, record: Mapping[str, Any], total_ram_gb: float | None
) -> dict[str, Any]:
    """The compact record the report and the sittings read."""

    video = record.get("video") or {}
    peaks = record.get("peaks") or {}
    return {
        "job": job.key,
        "case_id": job.case.case_id,
        "arm_id": job.arm.arm_id,
        "job_id": job_id,
        "status": record.get("status"),
        "wall_seconds": record.get("wall_seconds"),
        "cold_warm": "warm" if (record.get("before") or {}).get("running") else "cold",
        "ram_available_min_gb": peaks.get("ram_available_min_gb"),
        "peak_ram_used_gb": ram_used_gb(peaks, total_ram_gb),
        "vram_peak_mib": peaks.get("vram_peak_mib"),
        "pcie": record.get("pcie"),
        "error": record.get("error") or "",
        "video_path": video.get("path"),
        "video_sha256": video.get("sha256"),
        "video_metrics": video.get("metrics"),
    }


def adopt_joined(
    entry: dict[str, Any],
    raw: Mapping[str, Any],
    job_id: str,
    select: Callable[[Mapping[str, Any], str], dict[str, Any]],
) -> None:
    """Point a whole-driver job's record at its verified joined movie, not at the first artifact (a segment clip).

    When the movie cannot be proven the clip is dropped (``video_path`` None) and the reason recorded, so no sitting
    can rate a segment by mistake."""

    entry["first_artifact_path"] = entry.get("video_path")
    try:
        found = select(raw, job_id)
    except joined_mod.JoinedRefused as error:
        entry.update(
            video_path=None, video_sha256=None, video_metrics=None, joined_error=str(error)
        )
        return
    entry.update(
        video_path=found["path"],
        video_sha256=found["sha256"],
        video_metrics=None,  # the capture's metrics were of the first artifact
        joined={k: v for k, v in found.items() if k != "frame_md5"},
    )


def run_jobs(
    jobs: Sequence[Job],
    session: Session,
    workdir: Path,
    *,
    digest: str,
    total_ram_gb: float | None = None,
    rules: Any = None,
    digest_frames: Callable[[Path], str | None] = frames_digest,
    select_joined: Callable[[Mapping[str, Any], str], dict[str, Any]] = joined_mod.select_joined,
) -> tuple[int, dict[str, Any]]:
    """Run ``jobs`` in order: submit one, run it, record it.  Stops at the first stop rule.  Returns
    ``(exit code, the run record)``; the record is also written to ``run.json`` after every job."""

    from tools.acceptance.eval_suite_acceptance import StopRules

    rules = rules or StopRules(job_timeout_seconds=JOB_TIMEOUT_MINUTES * 60)
    record: dict[str, Any] = {"plan_digest": digest, "jobs": {}, "stopped": None}
    code = EXIT_OK
    workdir.mkdir(parents=True, exist_ok=True)

    def save() -> None:
        (workdir / RECORD).write_text(
            json.dumps(record, indent=1, sort_keys=True), encoding="utf-8"
        )

    for job in jobs:
        try:
            job_id = session.submit(job)
        except SubmitRefused as error:
            record["jobs"][job.key] = {"job": job.key, "status": "refused", "error": str(error)}
            code = EXIT_JOB_FAILED
            save()
            continue
        started = time.monotonic()
        raw = session.run(job_id, job)
        raw.setdefault("wall_seconds", round(time.monotonic() - started, 1))
        entry = job_record(job, job_id, raw, total_ram_gb)
        if job.arm.whole and entry["status"] == "completed":
            adopt_joined(entry, raw, job_id, select_joined)
        path = entry.get("video_path")
        if entry["status"] == "completed" and path and Path(path).is_file():
            entry["frames_digest"] = digest_frames(Path(path))
        record["jobs"][job.key] = entry
        if entry["status"] != "completed":
            code = EXIT_JOB_FAILED
        stop = rules.check(raw)
        save()
        if stop is not None:
            record["stopped"] = stop[0]
            code = {2: EXIT_DEVICE_LOSS}.get(stop[1], EXIT_STOPPED)
            save()
            break
    save()
    return code, record


__all__ = [
    "BASE_VERSION",
    "EXIT_DEVICE_LOSS",
    "EXIT_JOB_FAILED",
    "EXIT_OK",
    "EXIT_PREFLIGHT",
    "EXIT_REFUSED",
    "EXIT_STOPPED",
    "RECORD",
    "CapturingJobService",
    "RunSession",
    "SubmitRefused",
    "adopt_joined",
    "Submitter",
    "compile_jobs",
    "frames_digest",
    "job_record",
    "njr_summary",
    "ram_used_gb",
    "run_jobs",
]
