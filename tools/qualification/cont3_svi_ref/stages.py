"""The CONT-3 stages: suite files for the headless runner, the run driver, stage records and the hand-off frames.

Each stage is one eval suite (``stablenew.video-eval-suite.v3``) run by ``tools.acceptance.eval_suite_acceptance``, so the
jobs go through the canonical path (compile, ``JobService.submit_njrs``, queue, ``PipelineRunner.run_njr``) and the
headless runner's own preflight, telemetry and stop rules. ``parent`` makes one clip per picture; the hand-off frame is
chosen from it with the product's rule (``src.video.handoff_frame``) and every arm stage starts from that frame.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from src.video.handoff_frame import PICK_SHARPEST, choose
from src.video.video_eval_suite import SUITE_SCHEMA_V3
from tools.qualification.cont3_svi_ref import plan as plan_mod

#: Frames of the parent shown before the continuation, ending at the hand-off frame (the rating clip's lead-in).
LEAD_FRAMES = 16
EXIT_OK, EXIT_REFUSED, EXIT_DEVICE_LOSS, EXIT_STOPPED = 0, 1, 2, 5
#: A job that ran past this many minutes is a hang (the plan's failure rule).
JOB_TIMEOUT_MINUTES = 75


# ------------------------------------------------------------------ suites


def arm_id(stage: str) -> str:
    return stage.lower()


def stage_cases(
    plan: Mapping[str, Any],
    stage: str,
    sources: Mapping[str, plan_mod.PreparedSource],
    handoffs: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """The suite's cases for ``stage``, from the plan's segment table; a case without a needed hand-off is left out."""

    segments = plan["arms"][stage]["segments"]
    cases: list[dict[str, Any]] = []
    for case in plan["cases"]:
        name = case["case"]
        if name not in sources:
            continue
        needs_handoff = any("handoff" in rule for _n, _f, rule in segments)
        if needs_handoff and name not in handoffs:
            continue
        start = segments[0][2]
        image = sources[name].crop if start == "source=crop" else Path(handoffs[name]["png"])
        digest = sources[name].crop_sha256 if start == "source=crop" else handoffs[name]["sha256"]
        entry: dict[str, Any] = {
            "case_id": name,
            "image": str(image),
            "image_sha256": digest,
        }
        seeds = case["seeds"]
        if len(segments) == 1:
            entry.update(
                prompt=plan_mod.prompt_for(case, segments[0][0], plan), seed=seeds[segments[0][0]]
            )
        else:
            rows = []
            for motion, frames, rule in segments:
                row: dict[str, Any] = {
                    "prompt": plan_mod.prompt_for(case, motion, plan),
                    "frame_count": frames,
                    "seed": seeds[motion],
                }
                if rule == "provided=handoff":
                    row.update(
                        anchor_image=str(handoffs[name]["png"]),
                        anchor_sha256=handoffs[name]["sha256"],
                    )
                rows.append(row)
            entry["segments"] = rows
        entry["tags"] = [case["basis"]]
        cases.append(entry)
    return cases


def build_suite(
    plan: Mapping[str, Any],
    stage: str,
    sources: Mapping[str, plan_mod.PreparedSource],
    handoffs: Mapping[str, Mapping[str, Any]],
    out_dir: Path,
) -> Path:
    """Write ``<out_dir>/<stage>.suite.json`` and return it; the suite carries the plan's digest in its description."""

    cases = stage_cases(plan, stage, sources, handoffs)
    if not cases:
        raise ValueError(f"stage {stage} has no case to run")
    arm = arm_id(stage)
    suite = {
        "schema": SUITE_SCHEMA_V3,
        "suite_id": f"cont3-{arm}",
        "description": f"CONT-3 stage {stage} (plan digest {plan_mod.plan_digest(plan)}); "
        "every seed, prompt and frame count is from the plan block",
        "seed": 0,
        "baseline_arm": arm,
        "arms": [
            {
                "arm_id": arm,
                "label": f"CONT-3 {stage}",
                "backend": "video_workflow",
                "form": plan_mod.arm_form(plan, stage),
            }
        ],
        "cases": cases,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{stage}.suite.json"
    path.write_text(json.dumps(suite, indent=1), encoding="utf-8")
    return path


def stand_in_handoffs(
    sources: Mapping[str, plan_mod.PreparedSource],
) -> dict[str, dict[str, Any]]:
    """For a dry run only: the 480x832 crop stands in for each hand-off frame (same size, so the same compile)."""

    return {
        name: {"png": str(item.crop), "sha256": item.crop_sha256} for name, item in sources.items()
    }


# ------------------------------------------------------------------ stage records


def find_run_manifest(stage_dir: Path) -> Path:
    runs = sorted((stage_dir / "workspace" / "output" / "video_eval").glob("*/run.json"))
    if not runs:
        raise FileNotFoundError(f"no eval run under {stage_dir}")
    return runs[-1]


def _ledger_frames(ledger: Path, indexes: Sequence[int]) -> list[list[dict[str, Any]]]:
    data = json.loads(ledger.read_text(encoding="utf-8"))
    segments = {int(item["index"]): item for item in data.get("segments", [])}
    return [list(segments[i].get("frames") or []) if i in segments else [] for i in indexes]


def collect_stage(
    stage_dir: Path,
    *,
    sequence: bool,
    status_of: Callable[[str], str],
    frames_of: Callable[[str], Sequence[str]] | None = None,
    manifest_path: Path | None = None,
    output_root: Path | None = None,
) -> dict[str, Any]:
    """Record what a finished stage produced: per job its status and, for a completed one, its frames or ledger.

    ``status_of(job_id)`` and ``frames_of(job_id)`` read the stage's private repository (the caller supplies them; a test
    supplies fakes). A sequence's frames live in its ledger (``sequence_state.json``), found beside the run's output.
    """

    from src.video.sequence_locator import locate_ledger

    manifest_path = manifest_path or find_run_manifest(stage_dir)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    output_root = output_root or stage_dir / "workspace" / "output"
    jobs: list[dict[str, Any]] = []
    for job in manifest["jobs"]:
        record: dict[str, Any] = {
            "case_id": job["case_id"],
            "arm_id": job["arm_id"],
            "job_id": job["job_id"],
            "status": status_of(job["job_id"]),
        }
        if record["status"] == "completed":
            if sequence:
                record["ledger"] = locate_ledger(job["job_id"], [output_root])
            else:
                record["frames"] = [str(p) for p in (frames_of(job["job_id"]) if frames_of else ())]
        jobs.append(record)
    result = {"run_dir": str(manifest_path.parent), "jobs": jobs}
    (stage_dir / "stage.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def repository_readers(
    stage_dir: Path,
) -> tuple[Callable[[str], str], Callable[[str], list[str]], Any]:
    """``status_of`` and ``frames_of`` over the stage's own SQLite file (opened, read, then closed by the caller)."""

    from src.queue.job_repository import JobRepository

    repository = JobRepository(stage_dir / "workspace" / "jobs.sqlite3")
    status_of, frames_of = readers_over(repository, stage_dir / "decoded")
    return status_of, frames_of, repository


def readers_over(
    repository: Any, decoded_dir: Path
) -> tuple[Callable[[str], str], Callable[[str], list[str]]]:
    """``status_of`` and ``frames_of`` over any repository (the stage's own, or a snapshot of the app's)."""

    from src.video.storyboard_root import decode_job_frames, recorded_clip_frames

    def status_of(job_id: str) -> str:
        job = repository.get_job(job_id)
        return job.status.value if job is not None else "missing"

    def frames_of(job_id: str) -> list[str]:
        frames = recorded_clip_frames(repository, job_id)
        if not frames:  # an engine that keeps only its video: decode the un-smoothed clip (the product's fallback)
            frames = decode_job_frames(repository, job_id, decoded_dir / job_id[:12])
        return [str(frame) for frame in frames]

    return status_of, frames_of


# ------------------------------------------------------------------ hand-off frames


def choose_handoffs(
    parent: Mapping[str, Any], out_dir: Path, *, pick: str = PICK_SHARPEST
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """The hand-off frame of every completed parent, copied as PNG with the ``LEAD_FRAMES`` frames before it.

    Returns ``(handoffs, excluded)``; ``excluded`` names each case that cannot continue and why.
    """

    handoffs: dict[str, dict[str, Any]] = {}
    excluded: dict[str, str] = {}
    out_dir.mkdir(parents=True, exist_ok=True)
    for job in parent["jobs"]:
        case_id = job["case_id"]
        frames = list(job.get("frames") or ())
        if job["status"] != "completed":
            excluded[case_id] = f"the parent job {job['status']}"
            continue
        chosen = choose(frames, pick)
        if chosen.index is None:
            excluded[case_id] = "the parent's frames could not be read"
            continue
        if chosen.index + 1 < LEAD_FRAMES:
            excluded[case_id] = (
                f"only {chosen.index + 1} frames before the hand-off, need {LEAD_FRAMES}"
            )
            continue
        case_dir = out_dir / case_id
        lead_dir = case_dir / "lead"
        lead_dir.mkdir(parents=True, exist_ok=True)
        lead = []
        for number, source in enumerate(frames[chosen.index + 1 - LEAD_FRAMES : chosen.index + 1]):
            target = lead_dir / f"{number:02d}.png"
            with Image.open(source) as image:
                image.convert("RGB").save(target, format="PNG")
            lead.append(str(target))
        png = case_dir / "handoff.png"
        shutil.copyfile(lead[-1], png)
        handoffs[case_id] = {
            "png": str(png),
            "sha256": plan_mod.file_sha256(png),
            "index": chosen.index,
            "frame_count": chosen.frame_count,
            "describe": chosen.describe(),
            "lead": lead,
        }
    (out_dir / "handoff.json").write_text(
        json.dumps({"handoffs": handoffs, "excluded": excluded}, indent=1), encoding="utf-8"
    )
    return handoffs, excluded


# ------------------------------------------------------------------ the run


def run_stage(
    suite: Path,
    stage_dir: Path,
    runner: Callable[[list[str]], int],
) -> int:
    """One suite on the headless runner (its own preflight, telemetry and stop rules); returns its exit code."""

    return runner(
        [
            "--suite",
            str(suite),
            "--reports-dir",
            str(stage_dir),
            "--consecutive-failure-limit",
            "0",  # the plan: a failed job is recorded and the next one runs; device loss still halts
            "--job-timeout-minutes",
            str(JOB_TIMEOUT_MINUTES),
        ]
    )
