"""CONT-4 through the idle-GPU inbox: two batches, because hop 2 starts from frames that hop 1 has to make first.

1. ``--to-inbox phase1``: hop 1 (both arms, from the CONT-3 hand-off frame) and reach. One ``video_workflow`` intent per
   clip, review ``outputs`` (the app registers no sitting: every sitting that reaches the phone is built here, blind).
2. ``--collect phase1`` once those jobs are terminal: reads them back **by job id** from a snapshot of the app's
   repository, applies the plan's job-failure rule, and chooses each arm's own hand-off frame (the product's rule).
3. ``--to-inbox phase2``: hop 2 from each arm's own hand-off frame. Refused until phase 1 is collected.
4. ``--collect phase2``; then ``--build-sittings`` and ``--verdict``.

Nothing here contacts a GPU, backend, gateway or GUI. The inbox setting is the owner's; the batch only waits in
``incoming\\``. Every picture a batch names is a copy under the work folder, which must lie under a root the app allows for
batch sources (``batch_inbox_source_roots``).

Nothing in a batch's label, reason or file names says which arm a clip belongs to; the workflow ids of the clips themselves
are in the job (History shows them, as for any job), and the key from clip to arm stays in ``<work>/inbox.json``.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from PIL import Image

from src.pipeline.policy_warnings import CODE_VIDEO_EXPERIMENTAL
from tools.acceptance import inbox_batch
from tools.qualification.cont3_svi_ref import stages as base_stages
from tools.qualification.cont4_anchor import plan as plan_mod

CREATED_BY = "tools.qualification.cont4"
LABELS = {"phase1": "Continue check, part 1", "phase2": "Continue check, part 2"}


class PhaseRefused(Exception):
    """A phase cannot be written or collected yet; nothing was written."""


def batch_id_for(plan: Mapping[str, Any], phase: str) -> str:
    return f"cont4-{plan_mod.plan_digest(plan)[:12]}-{phase}"


def intent_for(job: plan_mod.Job, start: Path, end: Path | None) -> dict[str, Any]:
    """The ``video_workflow`` intent of one clip: the plan's seed, prompt and length, no smoothing, one source picture."""

    fields: dict[str, Any] = {
        "prompt": job.prompt,
        "seed": job.seed,
        "frames": job.frames,
        "smooth": False,
    }
    if end is not None:
        fields["end_anchor_path"] = str(end)
    return {
        "kind": "video_workflow",
        "workflow": job.workflow,
        "version": job.version,
        "fields": fields,
        "sources": [str(start)],
    }


def build_batch(
    plan: Mapping[str, Any],
    phase: str,
    intents: Sequence[Mapping[str, Any]],
    *,
    owner_plan: bool = False,
) -> dict[str, Any]:
    """The batch for one phase. Standing authorization waits for the owner's tap on the experimental warning; ``owner_plan``
    carries the plan digest and accepts that warning in the file, so use it only after the owner approved this digest."""

    digest = plan_mod.plan_digest(plan)
    authorization: dict[str, Any] | None = None
    warnings: tuple[str, ...] = ()
    if owner_plan:
        authorization = {
            "kind": "owner_plan",
            "reference": f"owner approval of plan digest {digest[:12]}",
        }
        warnings = (CODE_VIDEO_EXPERIMENTAL,)
    return inbox_batch.build_batch(
        batch_id=batch_id_for(plan, phase),
        label=LABELS[phase],
        reason=f"Continue check, plan {digest[:12]}",
        created_by=CREATED_BY,
        intents=intents,
        review={"kind": "outputs"},
        authorization=authorization,
        plan_digest="sha256:" + digest,
        accepted_warnings=warnings,
    )


def _record(work: Path) -> dict[str, Any]:
    path = work / "inbox.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def write_phase(
    plan: Mapping[str, Any],
    phase: str,
    jobs: Sequence[plan_mod.Job],
    intents: Sequence[Mapping[str, Any]],
    *,
    work: Path,
    inbox_root: Path | None,
    source_roots: Sequence[str],
    owner_plan: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Validate with the app's own validator, hand over, and remember each clip's job id in ``<work>/inbox.json``."""

    batch = build_batch(plan, phase, intents, owner_plan=owner_plan)
    target, checked = inbox_batch.write_batch(
        batch, source_roots=list(source_roots) or [str(work)], inbox_root=inbox_root
    )
    ids = inbox_batch.job_ids_for(checked, [1] * len(intents))
    record = _record(work)
    record[phase] = {
        "batch_id": checked.batch_id,
        "digest": checked.digest,
        "file": str(target),
        "jobs": [{"key": job.key, "job_id": job_id} for job, job_id in zip(jobs, ids, strict=True)],
    }
    work.mkdir(parents=True, exist_ok=True)
    (work / "inbox.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return target, record[phase]


# ------------------------------------------------------------------ phase 1 -> phase 2


def phase1_intents(
    jobs: Sequence[plan_mod.Job], pictures: Mapping[str, Path]
) -> list[dict[str, Any]]:
    return [
        intent_for(
            job,
            pictures[f"start:{job.case}"],
            pictures[f"end:{job.end_case}"] if job.end_case else None,
        )
        for job in jobs
    ]


def phase2_jobs(
    jobs: Sequence[plan_mod.Job], handoffs: Mapping[str, Mapping[str, Any]]
) -> tuple[list[plan_mod.Job], dict[str, str]]:
    """Hop 2 jobs whose arm has a hand-off frame of its own for the case; the rest are named with the reason."""

    wanted, skipped = [], {}
    for job in plan_mod.phase_jobs(jobs, "phase2"):
        if job.case in handoffs.get(job.arm, {}):
            wanted.append(job)
        else:
            skipped[job.key] = "its hop 1 clip failed or left no hand-off frame"
    return wanted, skipped


def phase2_intents(
    jobs: Sequence[plan_mod.Job],
    handoffs: Mapping[str, Mapping[str, Any]],
    pictures: Mapping[str, Path],
    folder: Path,
) -> list[dict[str, Any]]:
    """Each arm's hop 2 starts from its own hop 1 hand-off picture (copied under ``folder`` with a neutral name)."""

    folder.mkdir(parents=True, exist_ok=True)
    intents = []
    for number, job in enumerate(jobs, start=1):
        start = folder / f"hop2_{number:02d}_start.png"
        shutil.copyfile(handoffs[job.arm][job.case]["png"], start)
        intents.append(
            intent_for(job, start, pictures[f"end:{job.end_case}"] if job.end_case else None)
        )
    return intents


def stand_in_handoffs(
    evidence: Mapping[str, plan_mod.Evidence],
) -> dict[str, dict[str, dict[str, Any]]]:
    """For a dry run only: the CONT-3 hand-off frame stands in for each arm's own hop 1 hand-off (same size)."""

    return {
        arm: {case: {"png": str(item.handoff)} for case, item in evidence.items()}
        for arm in plan_mod.ARMS
    }


# ------------------------------------------------------------------ collecting


class Reader(Protocol):
    """What collecting needs from the app's repository (a fake stands in for it in tests)."""

    def results(self, job_ids: Sequence[str]) -> list[dict[str, Any]]: ...

    def frames(self, job_id: str) -> list[str]: ...

    def close(self) -> None: ...


class RepositoryReader:
    """A private snapshot of the app's repository: rows by job id, frames through the product's own readers."""

    def __init__(self, jobs_db: Path, work: Path, phase: str) -> None:
        from src.queue.job_repository import JobRepository

        self._snapshot = inbox_batch.snapshot_repository(
            jobs_db, work / "snapshot" / f"{phase}.sqlite3"
        )
        self._repository = JobRepository(self._snapshot)
        self._frames = base_stages.readers_over(self._repository, work / "decoded")[1]

    def results(self, job_ids: Sequence[str]) -> list[dict[str, Any]]:
        return inbox_batch.read_results(self._snapshot, job_ids)

    def frames(self, job_id: str) -> list[str]:
        return list(self._frames(job_id))

    def close(self) -> None:
        self._repository.close()


def _minutes(row: Mapping[str, Any]) -> float | None:
    try:
        start = datetime.fromisoformat(str(row["started_at"]))
        end = datetime.fromisoformat(str(row["completed_at"]))
    except (KeyError, TypeError, ValueError):
        return None
    return (end - start).total_seconds() / 60.0


def judge_job(plan: Mapping[str, Any], row: Mapping[str, Any], frames: Sequence[str]) -> list[str]:
    """The plan's job-failure rule: error or out of memory, crash, over 75 minutes, wrong size or length. [] = fine."""

    problems: list[str] = []
    if row["status"] != "completed":
        problems.append(f"the job ended {row['status']}" + _why(row))
        return problems
    minutes = _minutes(row)
    if minutes is not None and minutes > plan_mod.JOB_TIMEOUT_MINUTES:
        problems.append(f"it took {minutes:.0f} minutes (over {plan_mod.JOB_TIMEOUT_MINUTES})")
    if len(frames) != int(plan["frames"]):
        problems.append(f"it has {len(frames)} frames, the plan says {plan['frames']}")
    elif frames:
        try:
            with Image.open(frames[0]) as image:
                if image.size != tuple(plan["size"]):
                    problems.append(
                        f"its frames are {image.size[0]}x{image.size[1]}, not the plan's size"
                    )
        except OSError:
            problems.append("its first frame cannot be read")
    return problems


def _why(row: Mapping[str, Any]) -> str:
    message = str(row.get("error_message") or "").strip()
    return f": {message[:200]}" if message else ""


def collect_phase(
    plan: Mapping[str, Any],
    phase: str,
    *,
    work: Path,
    reader: Reader,
    choose_handoffs: Callable[
        [Mapping[str, Any], Path], tuple[dict[str, dict[str, Any]], dict[str, str]]
    ] = base_stages.choose_handoffs,
) -> dict[str, Any]:
    """Read a finished phase back by job id; refuses while any of its jobs is not finished.

    Writes ``<work>/records/<phase>.json``: per clip its status, problems (the failure rule), minutes, resource peaks and
    frames. Phase 1 also chooses each arm's own hand-off frame for every hop 1 clip that was fine.
    """

    entry = _record(work).get(phase)
    if not entry:
        raise PhaseRefused(f"no {phase} batch was written from {work}")
    rows = reader.results([item["job_id"] for item in entry["jobs"]])
    pending = [
        row["job_id"] for row in rows if row["status"] in ("queued", "running", "not_admitted")
    ]
    if pending:
        raise PhaseRefused(f"{len(pending)} of {len(rows)} {phase} job(s) are not finished yet")
    jobs: dict[str, dict[str, Any]] = {}
    for item, row in zip(entry["jobs"], rows, strict=True):
        frames = reader.frames(item["job_id"]) if row["status"] == "completed" else []
        problems = judge_job(plan, row, frames)
        jobs[item["key"]] = {
            "job_id": item["job_id"],
            "status": row["status"],
            "ok": not problems,
            "problems": problems,
            "minutes": _minutes(row),
            "peaks": row.get("peaks"),
            "frames": frames if not problems else [],
        }
    result: dict[str, Any] = {"phase": phase, "jobs": jobs}
    if phase == "phase1":
        result["handoffs"], result["excluded"] = _choose_per_arm(jobs, work, choose_handoffs)
    (work / "records").mkdir(parents=True, exist_ok=True)
    (work / "records" / f"{phase}.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def _choose_per_arm(
    jobs: Mapping[str, Mapping[str, Any]],
    work: Path,
    choose_handoffs: Callable[
        [Mapping[str, Any], Path], tuple[dict[str, dict[str, Any]], dict[str, str]]
    ],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    handoffs: dict[str, dict[str, Any]] = {}
    excluded: dict[str, str] = {}
    for arm in plan_mod.ARMS:
        parent = {
            "jobs": [
                {
                    "case_id": key.split(":")[2],
                    "status": "completed" if item["ok"] else "failed",
                    "frames": item["frames"],
                }
                for key, item in jobs.items()
                if key.startswith(f"hop1:{arm}:")
            ]
        }
        chosen, left_out = choose_handoffs(parent, work / "handoff" / arm)
        handoffs[arm] = chosen
        excluded.update({f"hop1:{arm}:{case}": why for case, why in left_out.items()})
    return handoffs, excluded


def load_records(work: Path, phase: str) -> dict[str, Any]:
    path = work / "records" / f"{phase}.json"
    if not path.is_file():
        raise PhaseRefused(f"{phase} has not been collected yet ({path} does not exist)")
    return json.loads(path.read_text(encoding="utf-8"))
