"""The run: one part at a time, one engine after the other, jobs in checkpoint order; it resumes.

Every picture is the frozen record of the plan on the app's own path (JobService, a private SQLite queue,
``PipelineRunner``); nothing here calls a backend. The app must be closed and both engines stopped; the engine of a
block is stopped again when the block ends, however it ends.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.comfy_facepass.run import (
    TIMEOUT_SECONDS,
    AppEngines,
    RunStopped,
    capture_masks,
    find_block,
    load_results,
)
from tools.qualification.comfy_packs import plan as plan_mod

STOP_FILE = "stop"
#: A job is tried this often in all; after that ``collect`` reports it as failed and the rest carries on.
ATTEMPTS = 2
#: This many failures in a row mean the engine is in trouble, not the job.
FAILURES_IN_A_ROW = 2


def failed_attempts(results: Mapping[str, Any], job_id: str) -> int:
    return sum(row["job_id"] == job_id for row in results["failures"])


def blocks(plan: Mapping[str, Any], part: int) -> list[tuple[str, str, list[dict[str, Any]]]]:
    """``(name, engine, jobs)`` in running order."""

    pairs = plan_mod.pairs_of(plan, part)
    return [
        (
            f"part{part}-{engine}",
            engine,
            [
                {"job_id": f"{pair['id']}-{engine}", "engine": engine, "pair": pair}
                for pair in pairs
            ],
        )
        for engine in plan_mod.part_of(plan, part)["engines"]
    ]


def left_to_run(
    plan: Mapping[str, Any], results: Mapping[str, Any], part: int
) -> list[tuple[str, str, list[dict[str, Any]]]]:
    done = {row["job_id"] for row in results["rows"]}
    found = []
    for name, engine, jobs in blocks(plan, part):
        todo = [
            job
            for job in jobs
            if job["job_id"] not in done and failed_attempts(results, job["job_id"]) < ATTEMPTS
        ]
        if todo:
            found.append((name, engine, todo))
    return found


def run_part(
    plan: Mapping[str, Any],
    root: Path,
    engines: Any,
    part: int,
    *,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """``engines``: ``require_stopped()``, ``block(engine, name)`` -> ``run(job) -> row``."""

    results = load_results(root, plan)
    todo = left_to_run(plan, results, part)
    if not todo:
        return results
    stop = root / STOP_FILE
    if stop.exists():
        raise plan_mod.PlanRefused(f"{stop} is there; remove it to run")
    engines.require_stopped()
    in_a_row = 0
    for name, engine, jobs in todo:
        model = None
        with engines.block(engine, name) as run_job:
            for job in jobs:
                row = run_job(job)
                wanted = job["pair"]["models"][engine]
                row.update(
                    job_id=job["job_id"],
                    pair=job["pair"]["id"],
                    engine=engine,
                    part=part,
                    # Its time holds a model load (and, for the first job of a block, a cold engine).
                    loads_model=wanted != model,
                )
                model = wanted
                completed = row["status"] == "completed"
                results["rows" if completed else "failures"].append(row)
                atomic_write_json(root / "results.json", results, indent=1)
                log(f"{name} {job['job_id']}: {row['status']} in {row['seconds']} s {row['error']}")
                in_a_row = 0 if completed else in_a_row + 1
                if in_a_row >= FAILURES_IN_A_ROW:
                    raise RunStopped(f"{in_a_row} jobs in a row failed, last {job['job_id']}")
                if stop.exists():
                    raise RunStopped(f"stopped after {job['job_id']}, because {stop} is there")
    left = left_to_run(plan, results, part)
    if left:
        names = [job["job_id"] for _name, _engine, jobs in left for job in jobs]
        raise RunStopped(f"failed once: {', '.join(names)}; the same command tries them again")
    return results


# -- the real engines -------------------------------------------------------------------------------------------------


@contextmanager
def capture_infotexts() -> Iterator[list[str]]:
    """The generation text Forge returns with each picture; it names the LoRAs Forge really loaded."""

    from src.pipeline.adetailer_effectiveness import response_infotexts
    from src.pipeline.executor import Pipeline

    original = Pipeline._extract_generation_info
    texts: list[str] = []

    def keeping(self: Any, response: dict[str, Any]) -> dict[str, Any]:
        texts.extend(response_infotexts(response) or [])
        return original(self, response)

    Pipeline._extract_generation_info = keeping  # type: ignore[method-assign]
    try:
        yield texts
    finally:
        Pipeline._extract_generation_info = original  # type: ignore[method-assign]


def manifests_of(output: Path, job_id: str) -> list[dict[str, Any]]:
    """Every stage's record of one job, in the order the stages ran."""

    found = []
    for path in output.rglob("manifests/*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("job_id") == job_id:
            found.append((path.stat().st_mtime_ns, payload))
    return [payload for _time, payload in sorted(found, key=lambda item: item[0])]


def _first(*values: Any) -> Any:
    return next((value for value in values if value is not None), None)


_NOT_INSTALLED = re.compile(r"The embedding (.+?) is not installed")


def _not_installed(node: Any) -> Iterator[str]:
    """The names a job's notices give as not installed, anywhere in its result or records."""

    if isinstance(node, str):
        yield from _NOT_INSTALLED.findall(node)
    elif isinstance(node, Mapping):
        yield from _not_installed(list(node.values()))
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _not_installed(value)


def facts_of(
    manifests: list[dict[str, Any]],
    masks: Mapping[str, list[str]],
    result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """What the engine's own records say about one finished job, in one form for both engines.

    ``result``: the job's result. A face pass that found nothing writes no manifest and is recorded only there.
    """

    manifests = manifests[::-1]  # the newest first: a job tried twice left records of both attempts

    base = next((m for m in manifests if m.get("stage") == "txt2img"), {})
    config = base.get("config") or {}
    comfy = base.get("comfy_sdxl") or base.get("comfy_klein") or {}
    loras = comfy.get("loras") or (comfy.get("assets") or {}).get("loras") or []
    textual = base.get("backend_textual_inversion") or {}
    faces = next((m for m in manifests if m.get("stage") == "adetailer"), None)
    localized = find_block([dict(result or {}), *manifests], "adetailer_localized")
    return {
        "model": base.get("model"),
        "seed": _first(base.get("actual_seed"), base.get("seed")),
        "variation_seed": _first(base.get("actual_subseed"), base.get("subseed")),
        "variation_strength": _first(base.get("subseed_strength"), config.get("subseed_strength")),
        "steps": config.get("steps"),
        "size": [config.get("width"), config.get("height")],
        "prompt": base.get("final_prompt"),
        "negative": base.get("final_negative_prompt"),
        "embeddings": comfy["embeddings"] if "embeddings" in comfy else textual.get("names"),
        "missing_embeddings": sorted(set(_not_installed([dict(result or {}), *manifests]))),
        "comfy_loras": [[lora.get("requested"), lora.get("weight")] for lora in loras],
        "approximations": comfy.get("approximations") or [],
        "face_pass": {
            "ran": faces is not None or localized is not None,
            "masks": {label: len(paths) for label, paths in masks.items()},
        },
    }


class PackEngines(AppEngines):
    """The two real engines of the face pass comparison, running the frozen records of this plan."""

    def require_stopped(self) -> None:
        from src.utils.single_instance import SingleInstanceLock

        lock = SingleInstanceLock()
        if not lock.acquire():
            raise plan_mod.PlanRefused("the app is open; close it first")
        lock.release()
        super().require_stopped()

    @contextmanager
    def block(self, engine: str, name: str) -> Iterator[Callable[[dict[str, Any]], dict[str, Any]]]:
        with super().block(engine, name) as run_job:
            yield lambda job: run_job({**job, "kind": "pack"})

    def _run(self, stack: Any, job: Mapping[str, Any], output: Path, job_id: str) -> dict[str, Any]:
        from src.controller.submission_policy_v26 import SubmissionPolicy
        from src.pipeline.njr_core_v26 import NormalizedJobRecord
        from tools.acceptance.img_forge_100_acceptance import _artifacts, _await_terminal
        from tools.qualification.vid110.monitor import ResourceSampler

        record = NormalizedJobRecord.from_dict(job["pair"]["records"][job["engine"]])
        sampler = ResourceSampler()
        masks_folder = self.root / "masks" / job_id
        with capture_masks(masks_folder) as masks, capture_infotexts() as texts:
            started = time.monotonic()
            with sampler:
                stack.service.submit_njrs([record], SubmissionPolicy(start_when_idle=True))
                entry = _await_terminal(stack.repository, record.job_id, TIMEOUT_SECONDS)
            seconds = round(time.monotonic() - started, 1)
        artifacts = _artifacts(entry.result or {})
        picture = artifacts[-1]["path"] if artifacts else ""
        status, error = entry.status.value, str(entry.error_message or "")
        if status == "completed" and not picture:
            status, error = "no_picture", error or "the job completed without a picture"
        folder = Path(record.output_plan.base_output_dir)
        return {
            "status": status,
            "error": error,
            "seconds": seconds,
            "peaks": sampler.peaks.as_dict(),
            "output": picture,
            "infotexts": list(texts),
            "facts": facts_of(manifests_of(folder, record.job_id), masks, entry.result),
        }


def require_output_folder(plan: Mapping[str, Any], root: Path) -> None:
    """The frozen records name their output folder, so a plan runs only where it was made."""

    for pair in plan["pairs"]:
        for record in pair["records"].values():
            folder = Path(record["output_plan"]["base_output_dir"])
            if folder.resolve() != (root / "output").resolve():
                raise plan_mod.PlanRefused(f"the plan was made for {folder.parent}, not for {root}")


__all__ = [
    "ATTEMPTS",
    "PackEngines",
    "RunStopped",
    "STOP_FILE",
    "blocks",
    "capture_infotexts",
    "facts_of",
    "failed_attempts",
    "left_to_run",
    "load_results",
    "manifests_of",
    "require_output_folder",
    "run_part",
]
