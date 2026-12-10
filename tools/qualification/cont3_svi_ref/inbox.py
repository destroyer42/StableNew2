"""CONT-3 through the idle-GPU inbox (IDLE-GPU-100 IG-8, section 6.1 batch (b)).

The screen keeps its plan, digest, sources, hand-off rule, sittings and verdict. Only the GPU work moves: instead of
``--run`` driving a stack with the app closed, the screen hands the running app two batches, one after the other,
because the arm stages start from hand-off frames that exist only after the parents have run:

1. ``--to-inbox parent``: one ``eval_suite_run`` (a clip per picture). Review ``outputs``.
2. ``--collect parent`` once those jobs are terminal: reads them back **by id** from a snapshot of the app's repository,
   chooses the hand-off frames with the product's rule and writes the same ``stages/parent/stage.json`` and
   ``handoff/handoff.json`` a ``--run`` writes.
3. ``--to-inbox arms``: one ``eval_suite_run`` per arm stage (A, B and C unless ``--without-c``). Review ``rating`` with a
   ``pairs`` sitting, so the screen is sent for phone rating.
4. ``--collect arms``: writes ``stages/<arm>/stage.json``; ``--build-sittings`` and ``--verdict`` then work as before.

No GPU, backend, gateway or GUI contact here, and the inbox setting is the owner's. Every file the screen writes must
sit under a root the app allows for batch sources (``batch_inbox_source_roots``, default the app's output folder): put
``--workdir`` there.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.app.batch_inbox.planning import eval_run_id
from src.video.video_eval_run import EVAL_OUTPUT_FOLDER, RUN_MANIFEST_NAME
from tools.acceptance import inbox_batch
from tools.qualification.cont3_svi_ref import plan as plan_mod
from tools.qualification.cont3_svi_ref import stages

CREATED_BY = "tools.qualification.cont3_svi_ref"
PHASES = ("parent", "arms")
EXIT_OK, EXIT_REFUSED = 0, 1


def phase_stages(plan: dict[str, Any], phase: str) -> tuple[str, ...]:
    """The arm stages follow the parents; ``--without-c`` is the plan's own variant."""

    wanted = (
        ("parent",)
        if phase == "parent"
        else tuple(s for s in plan_mod.stages_of(plan) if s != "parent")
    )
    return wanted


def batch_id_for(plan: dict[str, Any], phase: str) -> str:
    return f"cont3-{plan_mod.plan_digest(plan)[:12]}-{phase}"


def _suite_digest(path: Path) -> str:
    from src.video.video_eval_suite import load_eval_suite

    return "sha256:" + str(load_eval_suite(path).sha256).removeprefix("sha256:")


def build_batch(
    plan: dict[str, Any],
    phase: str,
    suites: dict[str, Path],
) -> dict[str, Any]:
    """One ``eval_suite_run`` intent per stage of the phase. The arms phase is the rated one."""

    intents = [
        {
            "kind": "eval_suite_run",
            "suite": str(suites[stage]),
            "suite_digest": _suite_digest(suites[stage]),
        }
        for stage in phase_stages(plan, phase)
    ]
    review = {"kind": "outputs"} if phase == "parent" else {"kind": "rating", "sitting": "pairs"}
    return inbox_batch.build_batch(
        batch_id=batch_id_for(plan, phase),
        label=f"CONT-3 SVI reference screen: {phase}"[:120],
        reason=f"CONT-3 screen stage(s) {', '.join(phase_stages(plan, phase))}, plan {plan_mod.plan_digest(plan)[:12]}",
        created_by=CREATED_BY,
        intents=intents,
        review=review,
        plan_digest="sha256:" + plan_mod.plan_digest(plan),
    )


def write_phase(
    plan: dict[str, Any],
    phase: str,
    suites: dict[str, Path],
    *,
    work: Path,
    inbox_root: Path | None,
    source_roots: list[str],
) -> tuple[Path, dict[str, Any]]:
    """Validate and hand over one phase's batch; remember it (and its jobs per intent) in ``<work>/inbox.json``."""

    batch = build_batch(plan, phase, suites)
    target, checked = inbox_batch.write_batch(
        batch, source_roots=source_roots or [str(work)], inbox_root=inbox_root
    )
    record_path = work / "inbox.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.is_file() else {}
    record[phase] = {
        "batch_id": checked.batch_id,
        "digest": checked.digest,
        "stages": list(phase_stages(plan, phase)),
        "file": str(target),
    }
    work.mkdir(parents=True, exist_ok=True)
    record_path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return target, record[phase]


def collect_phase(
    plan: dict[str, Any],
    phase: str,
    *,
    work: Path,
    output_root: Path,
    jobs_db: Path,
    on_parents: Callable[
        [dict[str, Any], Path], tuple[dict[str, Any], dict[str, str]]
    ] = stages.choose_handoffs,
) -> dict[str, Any]:
    """Read a finished phase back by job id; refuses while any of its jobs is still queued or running.

    Returns ``{stage: stage_record}``. The parent phase also writes the hand-off frames. The app's repository is only
    read, through a private snapshot.
    """

    record = json.loads((work / "inbox.json").read_text(encoding="utf-8")).get(phase)
    if not record:
        raise FileNotFoundError(f"no {phase} batch was written from {work}")
    batch_id = record["batch_id"]
    from src.queue.job_repository import JobRepository

    snapshot = inbox_batch.snapshot_repository(jobs_db, work / "snapshot" / f"{phase}.sqlite3")
    repository = JobRepository(snapshot)
    results: dict[str, Any] = {}
    try:
        status_of, frames_of = stages.readers_over(repository, work / "decoded")
        for index, stage in enumerate(record["stages"]):
            manifest = (
                output_root / EVAL_OUTPUT_FOLDER / eval_run_id(batch_id, index) / RUN_MANIFEST_NAME
            )
            if not manifest.is_file():
                raise FileNotFoundError(f"the app has not planned stage {stage} yet: {manifest}")
            ids = {
                job["job_id"] for job in json.loads(manifest.read_text(encoding="utf-8"))["jobs"]
            }
            pending = sorted(i for i in ids if status_of(i) in ("queued", "running", "missing"))
            if pending:
                raise RuntimeError(
                    f"stage {stage}: {len(pending)} of {len(ids)} job(s) are not finished yet"
                )
            stage_dir = work / "stages" / stage
            stage_dir.mkdir(parents=True, exist_ok=True)
            results[stage] = stages.collect_stage(
                stage_dir,
                sequence=stage != "parent",
                status_of=status_of,
                frames_of=frames_of,
                manifest_path=manifest,
                output_root=output_root,
            )
        if phase == "parent":
            handoffs, excluded = on_parents(results["parent"], work / "handoff")
            results["handoffs"] = {"handoffs": handoffs, "excluded": excluded}
    finally:
        repository.close()
    return results
