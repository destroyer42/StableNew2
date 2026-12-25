"""The run: blocks Forge, ComfyUI, ComfyUI, Forge after a discarded warm-up each, then the whole jobs; it resumes.

Every pass is a normal job (NJR, JobService, a private SQLite queue, ``PipelineRunner``); nothing here calls a backend.
The app must be closed and both engines stopped; both are stopped again when a block ends, however it ends.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.comfy_facepass import klein
from tools.qualification.comfy_facepass import plan as plan_mod

TIMEOUT_SECONDS = 900.0


class RunStopped(Exception):
    """A job did not complete; what finished stays recorded and the same command carries on."""


def load_results(root: Path, plan: Mapping[str, Any]) -> dict[str, Any]:
    path = root / "results.json"
    digest = plan_mod.plan_digest(plan)
    if not path.is_file():
        return {"plan_digest": digest, "rows": [], "failures": []}
    found = json.loads(path.read_text(encoding="utf-8"))
    if found["plan_digest"] != digest:
        raise plan_mod.PlanRefused(f"{path} belongs to another plan")
    return found


def blocks(plan: Mapping[str, Any]) -> list[tuple[str, str, list[dict[str, Any]]]]:
    """``(name, engine, jobs)`` in running order; a job is ``{"job_id", "engine", "kind", "case"}``."""

    if klein.is_klein(plan):
        return [("klein", plan_mod.COMFY, klein.jobs(plan))]
    half = len(plan["cases"]) // 2
    found = []
    for number, (engine, part) in enumerate(plan_mod.BLOCKS, start=1):
        cases = plan["cases"][part * half : (part + 1) * half]
        jobs = [
            {"job_id": f"{engine}-{c['id']}", "engine": engine, "kind": "pass", "case": c}
            for c in cases
        ]
        found.append((f"b{number}", engine, jobs))
    whole = [
        {"job_id": f"whole-{c['id']}", "engine": plan_mod.COMFY, "kind": "whole", "case": c}
        for c in plan_mod.whole_job_cases(plan)
    ]
    found.append(("whole", plan_mod.COMFY, whole))
    return found


def run_all(
    plan: Mapping[str, Any],
    root: Path,
    engines: Any,
    *,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """``engines``: ``require_stopped()``, ``block(engine, name)`` -> ``run(job) -> row``."""

    plan_mod.require_full(plan)
    results = load_results(root, plan)
    done = {r["job_id"] for r in results["rows"]}
    todo = [(n, e, [j for j in jobs if j["job_id"] not in done]) for n, e, jobs in blocks(plan)]
    todo = [block for block in todo if block[2]]
    if not todo:
        return results
    engines.require_stopped()
    for name, engine, jobs in todo:
        with engines.block(engine, name) as run_job:
            warm = (
                [] if name == "whole" else [{**jobs[0], "kind": "warmup", "job_id": f"warm-{name}"}]
            )
            for job in (*warm, *jobs):
                row = run_job(job)
                log(f"{name} {job['job_id']}: {row['status']} in {row['seconds']} s {row['error']}")
                row.update(job_id=job["job_id"], engine=engine, kind=job["kind"], block=name)
                row["case"] = job["case"]["id"]
                failed = row["status"] != "completed"
                if failed:
                    results["failures"].append(row)
                elif job["kind"] != "warmup":
                    results["rows"].append(row)
                atomic_write_json(root / "results.json", results, indent=1)
                if failed:
                    raise RunStopped(f"{job['job_id']}: {row['error'] or row['status']}")
    return results


# -- the real engines -------------------------------------------------------------------------------------------------


def job_config(plan: Mapping[str, Any], case: Mapping[str, Any], engine: str) -> dict[str, Any]:
    """The same settings and seed for both engines; only ``backend_id`` differs."""

    from src.pipeline.adetailer_localized import stamp_fresh_execution_mode

    section = {**plan["settings"], "seed": case["seed"]}
    section["adetailer_keep_character_lora"] = bool(case["lora_rule"])
    config: dict[str, Any] = {
        "adetailer": stamp_fresh_execution_mode(section),
        # Admission and the face pass read the checkpoint here; without it a re-work is "unclassified".
        "model": case["model"],
        "prompt_optimizer": {"enabled": False},
        "seed": case["seed"],
        "vae": case["vae"],
        "backend_options": {"image": {"backend_id": engine}},
    }
    if case.get("clip_skip"):
        config["clip_skip"] = case["clip_skip"]
    return config


def _into(njr: Any, output: Path) -> Any:
    """The same record, with its pictures in the run's own folder."""

    return replace(njr, output_plan=replace(njr.output_plan, base_output_dir=str(output)))


def build_njr(plan: Mapping[str, Any], job: Mapping[str, Any], output: Path, job_id: str) -> Any:
    case, engine = job["case"], job["engine"]
    if "arm" in job:
        from src.pipeline.cli_njr_builder import build_cli_njr

        njr = build_cli_njr(
            prompt=case["prompt"],
            config=klein.job_config(plan, case, job["arm"]),
            batch_size=1,
            run_name=job_id,
        )
        return _into(njr, output)
    config = job_config(plan, case, engine)
    if job["kind"] == "whole":
        from src.pipeline.cli_njr_builder import build_cli_njr

        from_picture = {
            key: config[key] for key in ("adetailer", "seed", "vae", "model", "backend_options")
        }
        txt2img = {
            **case["sampling"],
            "model": case["model"],
            "vae": case["vae"],
            "seed": case["seed"],
            "negative_prompt": case["negative_prompt"],
            "clip_skip": case.get("clip_skip") or 1,
            "batch_size": 1,
            "n_iter": 1,
            "enable_hr": False,
            "prompt_optimizer": {"enabled": False},
        }
        njr = build_cli_njr(
            prompt=case["prompt"],
            config={**from_picture, "txt2img": txt2img, "pipeline": {"adetailer_enabled": True}},
            batch_size=1,
            run_name=job_id,
        )
        return _into(njr, output)
    from src.pipeline.reprocess_builder import ReprocessJobBuilder

    return ReprocessJobBuilder(id_fn=lambda: job_id).build_reprocess_job(
        input_image_paths=[case["path"]],
        stages=["adetailer"],
        config=config,
        output_dir=str(output),
        prompt=case["prompt"],
        negative_prompt=case["negative_prompt"],
        model=case["model"],
        pack_name="facepass-compare",
    )


@contextmanager
def capture_masks(folder: Path) -> Iterator[dict[str, list[str]]]:
    """Save each mask as ``verify_and_composite`` reads it, for either engine: ``{"face": [png, ...]}``."""

    from src.pipeline import adetailer_localized as localized

    original = localized._decode_image
    masks: dict[str, list[str]] = {}

    def keeping(value: Any, what: str) -> Any:
        image = original(value, what)
        label, _, number = what.partition(" mask ")
        if number:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{label}-{number}.png"
            image.convert("L").save(path)
            masks.setdefault(label, []).append(str(path))
        return image

    localized._decode_image = keeping
    try:
        yield masks
    finally:
        localized._decode_image = original


@contextmanager
def count_comfy_starts() -> Iterator[list[int]]:
    from src.video.comfy_process_manager import ComfyProcessManager

    original = ComfyProcessManager.start
    count = [0]

    def counting(self: Any, *args: Any, **kwargs: Any) -> Any:
        count[0] += 1
        return original(self, *args, **kwargs)

    ComfyProcessManager.start = counting  # type: ignore[method-assign]
    try:
        yield count
    finally:
        ComfyProcessManager.start = original  # type: ignore[method-assign]


def find_block(node: Any, key: str) -> Any:
    """The first ``key`` anywhere in a job result or manifest."""

    if isinstance(node, Mapping):
        if key in node:
            return node[key]
        node = list(node.values())
    if isinstance(node, list | tuple):
        for value in node:
            found = find_block(value, key)
            if found is not None:
                return found
    return None


def comfy_endpoint() -> str:
    """Where the app's settings put ComfyUI; the image backend starts it there."""

    from src.video.comfy_process_manager import build_default_comfy_process_config

    config = build_default_comfy_process_config()
    if config is None or not config.base_url:
        raise plan_mod.PlanRefused("ComfyUI is not configured on this PC")
    return config.base_url


class AppEngines:
    """Forge under the app's WebUI process manager; ComfyUI is started and released by its own image backend."""

    def __init__(
        self, plan: Mapping[str, Any], root: Path, forge_profile: Mapping[str, Any]
    ) -> None:
        self.plan, self.root, self.profile = plan, root, dict(forge_profile)

    def require_stopped(self) -> None:
        import psutil

        ports = {
            int(url.rsplit(":", 1)[1].strip("/"))
            for url in (self.profile["endpoint"], comfy_endpoint())
        }
        busy = sorted(
            c.laddr.port
            for c in psutil.net_connections(kind="tcp")
            if c.status == "LISTEN" and c.laddr.port in ports
        )
        if busy:
            raise plan_mod.PlanRefused(f"an engine is already running (port {busy}); stop it first")

    @contextmanager
    def block(self, engine: str, name: str) -> Iterator[Callable[[dict[str, Any]], dict[str, Any]]]:
        from src.controller.ports.default_runtime_ports import DefaultImageRuntimePorts
        from src.services.runtime_warm_hold import end_runtime_warm_hold
        from src.utils.single_instance import SingleInstanceLock
        from tools.acceptance.img_comfy_381_compare import build_stack
        from tools.acceptance.img_forge_100_acceptance import ManagedWebUIRuntime

        endpoint = self.profile["endpoint"]
        client = DefaultImageRuntimePorts(runtime_identity=plan_mod.FORGE).create_client(
            base_url=endpoint
        )
        forge = lock = stack = None
        attempt = f"{name}-{time.strftime('%Y%m%d-%H%M%S')}"
        try:
            if engine == plan_mod.FORGE:
                forge = ManagedWebUIRuntime(self.profile, plan_mod.FORGE)  # takes the app's lock
                forge.start()
            else:
                lock = SingleInstanceLock()
                if not lock.acquire():
                    raise RunStopped("the app is running; close it first")
            output = self.root / "output" / attempt
            stack = build_stack(self.root / "state" / attempt, output, client)

            def run_job(job: dict[str, Any]) -> dict[str, Any]:
                if job["kind"] == "whole":
                    end_runtime_warm_hold("each whole job starts from a stopped ComfyUI")
                return self._run(stack, job, output, f"{attempt}-{job['job_id']}")

            yield run_job
        finally:
            if stack is not None:
                stack.service.stop()
                stack.repository.close()
            end_runtime_warm_hold("comparison block finished")
            if forge is not None:
                forge.stop()
            if lock is not None:
                lock.release()

    def _run(self, stack: Any, job: Mapping[str, Any], output: Path, job_id: str) -> dict[str, Any]:
        from src.controller.submission_policy_v26 import SubmissionPolicy
        from tools.acceptance.img_forge_100_acceptance import _artifacts, _await_terminal
        from tools.qualification.vid110.monitor import ResourceSampler

        njr = build_njr(self.plan, job, output, job_id)
        sampler = ResourceSampler()
        with capture_masks(self.root / "masks" / job_id) as masks, count_comfy_starts() as starts:
            started = time.monotonic()
            with sampler:
                stack.service.submit_njrs([njr], SubmissionPolicy(start_when_idle=True))
                entry = _await_terminal(stack.repository, njr.job_id, TIMEOUT_SECONDS)
            seconds = round(time.monotonic() - started, 1)
        result = entry.result or {}
        artifacts = _artifacts(result)
        # Every stage's manifest: a whole job's first one is the picture's, not the pass's.
        records = [result] + [
            json.loads(Path(a["manifest"]).read_text(encoding="utf-8"))
            for a in artifacts
            if a.get("manifest") and Path(a["manifest"]).is_file()
        ]
        localized = find_block(records, "adetailer_localized") or {}
        # A pass with no mask publishes nothing: the input picture is its result.
        picture = artifacts[-1]["path"] if artifacts else job["case"]["path"]
        return {
            "status": entry.status.value,
            "error": str(entry.error_message or ""),
            "seconds": seconds,
            "peaks": sampler.peaks.as_dict(),
            "output": picture,
            "masks": dict(masks),
            "preserved": bool((localized.get("preservation") or {}).get("verified")),
            "facepass": find_block(records, "comfy_facepass"),
            "comfy_starts": starts[0],
        }


__all__ = [
    "AppEngines",
    "RunStopped",
    "blocks",
    "build_njr",
    "capture_masks",
    "job_config",
    "load_results",
    "run_all",
]
