"""LIM-VIDEO physical acceptance: A14B start-and-end (1.1.0) and SVI (1.3.0) at the full-picture sizes.

Plan: ``docs/work_packages/LIM-VIDEO_gpu_plan.md``.  The owner must authorize the run; it needs StableNew closed.

It reuses the PR-VID-190 harness unchanged for the isolated scratch workspace and queue, the resource sampler and the
observation helpers (production chain ``VideoWorkflowController -> NJR -> JobService -> SQLite ->
PipelineRunner.run_njr -> ComfyWorkflowVideoBackend``; the operator's Comfy settings are read-only).  Nothing here
stops or kills a process other than a ComfyUI this run's own manager launched.  A live external ComfyUI or A1111 refuses
the run at preflight.

    python -m tools.acceptance.lim_video_acceptance <cases.json> --dry
    python -m tools.acceptance.lim_video_acceptance <cases.json> [--only F1,S1] [--reports-dir DIR]

``cases.json`` lists the owner's start and end pictures (paths relative to the file)::

    {"cases": [{"case_id": "a_square", "start": "a_sq_start.png", "end": "a_sq_end.png",
                "prompt": "she turns toward the camera and smiles", "expect": [624, 624]}, ...]}

Every case becomes one start-and-end job (labels F1..) then one SVI single-clip job (labels S1..) at 81 frames, FLF
first so the warm hold is not swapped between workflows.  ``--dry`` resolves and prints the plan (the size each
workflow chooses, the crop, the warnings) with no preflight, no ComfyUI contact and no GPU use; it exits 1 when a
case's size differs from its ``expect``.  Peak VRAM, the host-RAM low and wall time are recorded, never a stop
(``docs/Subsystems/Testing/TESTING_AND_CI.md`` section 11d); the run stops only on an error, a crash, device loss or a
hang past the history timeout.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from tools.acceptance import vid190_queue_recycling_acceptance as harness

REPORTS_DIR = "reports/lim_video"
FRAMES = 81
FLF_ID, FLF_VERSION = "wan22_i2v_a14b_flf_v1", "1.1.0"
SVI_ID, SVI_VERSION = "wan22_i2v_a14b_svi", "1.3.0"
SEED_BASE = 41000


@dataclass(frozen=True)
class Case:
    case_id: str
    start: Path
    end: Path
    prompt: str
    expect: tuple[int, int]


def load_cases(path: Path) -> list[Case]:
    """Read and validate the owner's cases; any problem is a ``ValueError`` naming it."""

    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("cases") if isinstance(data, dict) else None
    if not rows:
        raise ValueError("the cases file needs a non-empty 'cases' list")
    cases: list[Case] = []
    for row in rows:
        case_id = str(row.get("case_id") or "").strip()
        prompt = str(row.get("prompt") or "").strip()
        expect = row.get("expect")
        if not case_id or not prompt or not (isinstance(expect, list) and len(expect) == 2):
            raise ValueError(
                f"case {case_id or row!r} needs case_id, prompt and expect [width, height]"
            )
        start, end = (path.parent / str(row.get(key) or "") for key in ("start", "end"))
        for label, picture in (("start", start), ("end", end)):
            if not picture.is_file():
                raise ValueError(f"case {case_id}: the {label} picture does not exist: {picture}")
        cases.append(Case(case_id, start, end, prompt, (int(expect[0]), int(expect[1]))))
    if len({case.case_id for case in cases}) != len(cases):
        raise ValueError("case ids must be unique")
    return cases


def resolved_size(workflow: tuple[str, str], start: Path) -> tuple[int, int]:
    """The frame size ``workflow`` chooses for ``start`` (its catalog policy; nothing is written)."""

    from src.video.workflow_registry import build_default_workflow_registry
    from src.video.workflow_source_preparation import resolve_declared_target

    spec = build_default_workflow_registry().get(*workflow, allow_experimental=True)
    with Image.open(start) as image:
        width, height = image.size
    target = resolve_declared_target(spec.backend_defaults["source_preparation"], width, height)[1]
    return int(target["width"]), int(target["height"])


def plan_jobs(cases: list[Case], *, frames: int = FRAMES) -> list[dict[str, Any]]:
    """One start-and-end job per case, then one SVI single clip per case; every job has its own frozen seed."""

    jobs: list[dict[str, Any]] = []
    for prefix, (workflow_id, version), takes_end in (
        ("F", (FLF_ID, FLF_VERSION), True),
        ("S", (SVI_ID, SVI_VERSION), False),
    ):
        for number, case in enumerate(cases, start=1):
            size = resolved_size((workflow_id, version), case.start)
            jobs.append(
                {
                    "label": f"{prefix}{number}",
                    "case_id": case.case_id,
                    "workflow_id": workflow_id,
                    "workflow_version": version,
                    "frames": frames,
                    "seed": SEED_BASE + len(jobs),
                    "start": str(case.start),
                    "end": str(case.end) if takes_end else None,
                    "prompt": case.prompt,
                    "expect": list(case.expect),
                    "chosen": list(size),
                    "size_matches_expect": size == case.expect,
                }
            )
    return jobs


def _submit(stack: Any, workspace: Path, job: dict[str, Any]) -> str:
    from types import SimpleNamespace

    from src.controller.video_workflow_controller import VideoWorkflowController

    app = SimpleNamespace(job_service=stack.service, output_dir=str(workspace / "output"))
    form: dict[str, Any] = {
        "workflow_id": job["workflow_id"],
        "workflow_version": job["workflow_version"],
        "prompt": job["prompt"],
        "seed": str(job["seed"]),
        "frame_count": job["frames"],
        "experimental_opt_in": True,
    }
    if job["end"]:
        form["end_anchor_path"] = job["end"]
    return VideoWorkflowController(app_controller=app).submit_video_workflow_job(
        source_image_path=Path(job["start"]), form_data=form
    )


def _admission_record(stack: Any, job_id: str, job: dict[str, Any]) -> dict[str, Any]:
    record = stack.queue.get_job(job_id)._normalized_record
    stage = record.stage_chain[0].to_dict()["extra"]
    prepared = (stage.get("source_preparation") or {}).get("target_dimensions") or {}
    warnings = (getattr(record, "extra_metadata", None) or {}).get("accepted_warnings") or []
    return {
        "label": job["label"],
        "job_id": job_id,
        "workflow": f"{stage.get('workflow_id')}@{stage.get('workflow_version')}",
        "frame_count": stage.get("frame_count"),
        "seed": stage.get("seed"),
        "target": [prepared.get("width"), prepared.get("height")],
        "expected": job["expect"],
        "warning_codes": [item.get("code") for item in warnings if isinstance(item, dict)],
        "end_anchor": bool(stage.get("end_anchor_path")),
    }


def run(args: argparse.Namespace, jobs: list[dict[str, Any]], state: dict[str, Any]) -> int:
    workspace = Path(args.reports_dir) / "workspace"
    evidence: dict[str, Any] = {"plan": jobs, "preflight": state, "jobs": [], "admission": []}
    stack = harness._Stack()
    code = 1
    try:
        harness._build_stack(stack, workspace)
        comfy_url = state["comfy_base_url"]
        selected = [job for job in jobs if not args.only or job["label"] in args.only]
        queued = []
        for job in selected:
            job_id = _submit(stack, workspace, job)
            queued.append((job, job_id))
            evidence["admission"].append(_admission_record(stack, job_id, job))
        evidence["queued_before_first_dispatch"] = len(queued)
        for job, job_id in queued:
            record = harness._run_one(stack, job_id, job["label"], job["frames"], comfy_url)
            record["workflow"] = f"{job['workflow_id']}@{job['workflow_version']}"
            evidence["jobs"].append(record)
            harness._write_evidence(evidence)
            if harness._device_loss(record):
                evidence["hard_stop"] = (
                    f"GPU device-loss signal after {job['label']}; no further dispatch"
                )
                code = 2
                break
        else:
            done = [record["status"] == "completed" for record in evidence["jobs"]]
            code = 0 if done and all(done) else 1
        evidence["final_gpu"] = harness._driver_gpu()
    except BaseException as exc:
        evidence["aborted"] = f"{type(exc).__name__}: {exc}"[:500]
        raise
    finally:
        owned, errors = harness._teardown(stack)
        evidence["teardown_stopped_owned_comfy"] = owned
        evidence["teardown_errors"] = errors
        harness._write_evidence(evidence)
    print(json.dumps(evidence, indent=2))
    return code or (1 if errors else 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases")
    parser.add_argument(
        "--dry", action="store_true", help="print the plan only; no preflight, no ComfyUI, no GPU"
    )
    parser.add_argument("--reports-dir", default=REPORTS_DIR)
    parser.add_argument("--frames", type=int, default=FRAMES)
    parser.add_argument(
        "--only",
        type=lambda text: [part.strip() for part in text.split(",") if part.strip()],
        default=[],
        help="comma-separated job labels to run (default: all)",
    )
    args = parser.parse_args(argv)
    harness.REPORTS = Path(args.reports_dir)
    jobs = plan_jobs(load_cases(Path(args.cases)), frames=args.frames)
    print(json.dumps(jobs, indent=2))
    if not all(job["size_matches_expect"] for job in jobs):
        print(
            "STOP: a case's chosen size differs from its 'expect'; fix the picture or the manifest."
        )
        return 1
    if args.dry:
        return 0
    state = harness.preflight()
    print(json.dumps(state, indent=2))
    if state["comfy_endpoint_state"] != "free" or state["a1111_endpoint_state"] not in {
        "free",
        "unconfigured",
    }:
        print(
            "STOP: a ComfyUI or A1111 is serving its endpoint; close it yourself first (it is never adopted)."
        )
        return 3
    return run(args, jobs, state)


if __name__ == "__main__":
    sys.exit(main())
