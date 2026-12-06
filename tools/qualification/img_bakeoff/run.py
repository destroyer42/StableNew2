"""The offline compile and the guarded, chunked run of the IMG-BAKEOFF plan.

Every job goes the canonical way: ``freeze_njr`` of ``tools/acceptance/image_model_smoke.py`` (``build_cli_njr``: model policy and
profile freezing) -> ``JobService.submit_njrs`` -> SQLite queue -> ``PipelineRunner.run_njr`` -> the backend the NJR names. The
executor is the smoke's own ``_Real``, subclassed only to give each job its prompt, negative, seed and run name. This module adds
no queue, runner, compiler or history.

Guards (the smoke's): the StableNew app (port 47631) or a ComfyUI or Forge it did not launch refuses the run before anything
starts; device loss, a job past the timeout and three failures in a row stop it. Nothing is closed, killed or restarted; the
managed Forge is started and stopped only through ``WebUIProcessManager`` by the smoke executor, and is stopped again before a
chunk moves on to ComfyUI or the Diffusers child so the GPU is free for them.

Per job it records seconds (cold or warm), peak VRAM, the lowest free host RAM, the PCIe link width and the GPU temperature.
"""

from __future__ import annotations

import csv
import hashlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.acceptance import image_model_smoke as smoke
from tools.qualification.char_lib_cls1.run import APP_PORT, port_open
from tools.qualification.img_bakeoff import plan as plan_mod
from tools.qualification.img_bakeoff import state as state_mod
from tools.qualification.img_bakeoff.plan import FORGE, Job, Plan

EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_GUARD, EXIT_COMPILE, EXIT_INCOMPLETE = range(6)
JOB_TIMEOUT_SECONDS = 900.0
CONSECUTIVE_FAILURE_LIMIT = smoke.CONSECUTIVE_FAILURE_LIMIT
DEVICE_LOSS = smoke._DEVICE_LOSS
SPEED_COLUMNS = (
    "key",
    "chunk",
    "checkpoint",
    "prompt",
    "seed_index",
    "seed",
    "status",
    "backend",
    "cold",
    "wall_seconds",
    "vram_peak_mib",
    "ram_available_min_gb",
    "pcie_width_min",
    "temp_peak_c",
    "x16",
    "folder",
    "at",
)


class RunRefused(Exception):
    """The run is refused before anything starts (the app or a Forge is up, a digest or a folder differs)."""


class JobRefused(Exception):
    """The profile, policy or caption refused the job before dispatch: a finding about the family, not a failure."""


# ------------------------------------------------------------------------------------------------- the model jobs


@dataclass(frozen=True)
class BakeoffJob(smoke.ModelJob):
    """A smoke ``ModelJob`` that carries its own prompt, negative, seed and run name (private text: not in ``repr``)."""

    prompt: str = field(default="", repr=False)
    negative_prompt: str = field(default="", repr=False)
    seed: int = 0
    run_name: str = ""
    key: str = ""


_SMOKE_FAMILY = {
    "SDXL": "sdxl",
    "Z-Image": "z_image",
    "Qwen-Image": "qwen_image",
    "Ideogram": "ideogram",
}


def smoke_family(ckpt: plan_mod.Checkpoint) -> str:
    if ckpt.family == "FLUX":
        return "flux1" if ckpt.id.startswith("flux1") else "flux2_klein"
    return _SMOKE_FAMILY[ckpt.family]


def model_job_for(plan: Plan, job: Job, *, key: str | None = None) -> BakeoffJob:
    """The smoke ``ModelJob`` of one plan job: the checkpoint's model, backend, size and recipe, and the job's own prompt."""

    ckpt = plan.checkpoint(job.checkpoint)
    key = key or plan.job_key(job)
    return BakeoffJob(
        label=f"{ckpt.id}-{job.prompt}-s{job.seed_index}".lower(),
        model=ckpt.model,
        display=ckpt.display,
        family=smoke_family(ckpt),
        backend=ckpt.backend,
        width=job.width,
        height=job.height,
        steps=ckpt.steps,
        sampler=ckpt.sampler,
        scheduler=ckpt.scheduler,
        cfg_scale=ckpt.cfg_scale,
        clip_skip=ckpt.clip_skip,
        profile=plan.profile_refs.get(ckpt.id, ""),
        estimate_seconds=int(ckpt.seconds),
        prompt=job.positive,
        negative_prompt=job.negative,
        seed=job.seed,
        run_name=f"bakeoff-{key[:16]}",
        key=key,
    )


def freeze(job: BakeoffJob, output_dir: Path) -> Any:
    """The NJR for one job, through the smoke's own ``freeze_njr``. A policy refusal is ``JobRefused``."""

    try:
        return smoke.freeze_njr(
            job,
            output_dir,
            prompt=job.prompt,
            seed=job.seed,
            negative_prompt=job.negative_prompt,
            run_name=job.run_name,
        )
    except (
        ValueError
    ) as exc:  # profile and caption refusals are ValueErrors (KleinProfileError, CaptionError, ...)
        raise JobRefused(f"{type(exc).__name__}: {exc}"[:300]) from exc


def prepare_environment(webui_root: Path | None = None) -> list[str]:
    """The application's startup family lookups and the picker's FLUX.1 header evidence, as the smoke does (reads headers only).

    Returns one note per checkpoint the picker blocks or warns about, by file name; nothing is hashed or contacted.
    """

    smoke.install_lookups()
    notes: list[str] = []
    root = webui_root or smoke._webui_root("")
    if root is None or not (root / "models").is_dir():
        return [
            "no WebUI folder is configured: FLUX.1 files cannot be recognised from their headers"
        ]
    from tools.diagnostics.model_file_audit import checkpoint_pickers

    pickers = checkpoint_pickers(root)
    smoke.install_picker_variants(pickers)
    wanted = {c.model: c for c in plan_mod.CATALOG if c.backend == FORGE}
    for row in pickers:
        ckpt = wanted.get(str(row.get("name")))
        if ckpt is None:
            continue
        if row.get("block"):
            notes.append(f"{ckpt.id}: the picker blocks it: {str(row['block'])[:160]}")
        elif row.get("warning"):
            notes.append(f"{ckpt.id}: the picker warns: {str(row['warning'])[:160]}")
    return notes


# ---------------------------------------------------------------------------------------------------- offline compile


@dataclass
class CompileReport:
    rows: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    digest: str = ""

    @property
    def ok(self) -> bool:
        return not self.problems and not self.refused


def _row(job: Job, record: Any) -> dict[str, Any]:
    stage = record.stages[0]
    return {
        "checkpoint": job.checkpoint,
        "prompt": job.prompt,
        "seed_index": job.seed_index,
        "model": str(getattr(record, "base_model", "") or ""),
        "width": int(record.width),
        "height": int(record.height),
        "steps": int(stage.steps),
        "sampler": str(stage.sampler_name or ""),
        "scheduler": str(stage.scheduler or ""),
        "cfg_scale": float(stage.cfg_scale or 0.0),
        "seed": int(record.provenance.seed),
        "positive_sha256": hashlib.sha256(str(record.positive_prompt).encode()).hexdigest(),
        "negative_sha256": hashlib.sha256(str(record.negative_prompt or "").encode()).hexdigest(),
    }


def compile_jobs(
    plan: Plan,
    jobs: Sequence[Job],
    *,
    output_dir: Path,
    freezer: Callable[[BakeoffJob, Path], Any] = freeze,
) -> CompileReport:
    """Freeze every job offline (no GPU, no app) and check the NJR is what the plan says.

    Checked per job: the compile accepts it (a refusal is listed, with the reason), the frozen prompt and negative equal the
    plan's translation, the seed and size are the plan's, and for the caption form the frozen prompt verifies as an Ideogram 4
    caption with the plan's caption SHA-256. The intent digest covers the frozen rows.
    """

    from src.image_backends.ideogram4_caption import CaptionError, resolve_caption

    report = CompileReport()
    for job in jobs:
        label = f"{job.checkpoint} / {job.prompt} / seed {job.seed_index}"
        try:
            record = freezer(model_job_for(plan, job), output_dir)
        except JobRefused as exc:
            report.refused.append(f"{label}: refused: {exc}")
            continue
        except Exception as exc:  # noqa: BLE001 - one job that cannot be frozen is a finding, the rest still compile
            report.problems.append(f"{label}: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        found = _row(job, record)
        report.rows.append(found)
        if hashlib.sha256(str(record.positive_prompt).encode()).hexdigest() != job.prompt_sha256:
            report.problems.append(f"{label}: the frozen prompt is not the planned translation")
        if found["negative_sha256"] != job.negative_sha256:
            report.problems.append(f"{label}: the frozen negative is not the planned one")
        if found["seed"] != job.seed or (found["width"], found["height"]) != (
            job.width,
            job.height,
        ):
            report.problems.append(f"{label}: the frozen seed or size is not the plan's")
        if job.caption_sha256:
            try:
                if resolve_caption(str(record.positive_prompt)).sha256 != job.caption_sha256:
                    report.problems.append(
                        f"{label}: the caption's SHA-256 differs from the plan's"
                    )
            except CaptionError as exc:
                report.problems.append(
                    f"{label}: the caption does not verify: {'; '.join(exc.findings)[:200]}"
                )
    report.digest = hashlib.sha256(plan_mod.canonical_json(report.rows).encode()).hexdigest()
    return report


# ------------------------------------------------------------------------------------------------------- the guards


def _default_app_running() -> bool:
    if port_open("127.0.0.1", APP_PORT):
        return True
    from tools.acceptance.eval_suite_acceptance import gui_is_running

    return bool(gui_is_running())


def _default_preflight() -> dict[str, Any]:
    from tools.acceptance import vid190_queue_recycling_acceptance as harness

    return harness.preflight()


@dataclass
class Guards:
    """What must be quiet before the first runtime starts. Both probes are injectable (tests; no socket, no HTTP)."""

    app_running: Callable[[], bool] = _default_app_running
    preflight: Callable[[], dict[str, Any]] = _default_preflight

    def check(self) -> dict[str, Any]:
        running = bool(self.app_running())
        if running:
            raise RunRefused(
                f"StableNew is running (port {APP_PORT}). Close it (normal close, empty queue), then run this again; "
                "nothing was started."
            )
        state = self.preflight()
        problems = smoke.refusals(state, False)
        if problems:
            raise RunRefused(
                "; ".join(problems)
                + " This harness never adopts or kills a runtime; nothing was started."
            )
        return state


# --------------------------------------------------------------------------------------------------- picture checks


def looks_like_flat_card(path: str | Path) -> bool:
    """A candidate for Ideogram's learned "blocked" card: a nearly flat, nearly colourless picture (LIM-IDEO).

    Most pixels sit within a few levels of one grey, with almost no colour. A heuristic only: the owner's ``blocked`` reject
    confirms it, and the picture is kept and ranked either way. A truly blank picture is caught earlier (``image_problem``).
    """

    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        small = np.asarray(image.convert("RGB").resize((64, 64)), dtype=float)
    luma = small.mean(axis=2)
    colour = float((small.max(axis=2) - small.min(axis=2)).mean())
    median = float(np.median(luma))
    near = float((np.abs(luma - median) <= 8).mean())
    return colour < 8.0 and near >= 0.90 and 40.0 <= median <= 235.0


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


# ------------------------------------------------------------------------------------------------------ the executor


@dataclass
class Outcome:
    """What one job left behind (the smoke row, reduced to what the state and the speed table need)."""

    status: str  # completed | failed | timeout | refused
    error: str = ""
    output: str = ""
    wall_seconds: float | str = ""
    vram_peak_mib: Any = ""
    ram_available_min_gb: Any = ""
    pcie_width_min: Any = ""
    temp_peak_c: Any = ""


def outcome_of(row: smoke.SmokeRow) -> Outcome:
    status = row.status
    if status != "completed" and row.error.startswith("JobRefused"):
        status = "refused"
    elif status not in ("completed", "timeout", "refused"):
        status = "failed"
    return Outcome(
        status=status,
        error=row.error,
        output=row.output,
        wall_seconds=row.wall_seconds,
        vram_peak_mib=row.vram_peak_mib,
        ram_available_min_gb=row.ram_available_min_gb,
        pcie_width_min=row.pcie_width_min,
        temp_peak_c=row.extra.get("temp_peak_c", ""),
    )


class RealExecutor(smoke._Real):
    """The smoke's executor with its own prompts. ``freeze`` is the only behaviour changed, plus Forge's release.

    The smoke keeps Forge up for the rest of a run because Forge goes last there. Here Forge goes first, so it is stopped (the
    process this executor started, through ``WebUIProcessManager``) when the chunk moves to ComfyUI or the Diffusers child.
    """

    def freeze(self, job: smoke.ModelJob) -> Any:
        assert isinstance(job, BakeoffJob)
        return freeze(job, self.reports / "output")

    def on_backend_change(self, backend: str) -> None:
        if backend != FORGE and self.runtime is not None:
            self.runtime.stop()
            self.runtime = None
        super().on_backend_change(backend)

    def execute(self, job: BakeoffJob) -> Outcome:
        return outcome_of(self(job))


Executor = Callable[[BakeoffJob], Outcome]


# --------------------------------------------------------------------------------------------------- the run folder


def next_run_folder(run_dir: Path, tag: str) -> Path:
    """``runs/<tag>-<n>``: one past the highest number used for the tag, so a folder is never reused."""

    base = run_dir / "runs"
    used = [
        int(p.name.rsplit("-", 1)[1])
        for p in base.glob(f"{tag}-*")
        if p.is_dir() and p.name.rsplit("-", 1)[1].isdigit()
    ]
    return base / f"{tag}-{max(used, default=0) + 1}"


def write_plan_record(plan: Plan, run_dir: Path) -> None:
    """``plan.json`` (hashes only, no prompt text). An existing record of another digest refuses: evidence is never overwritten."""

    from src.utils.atomic_io import atomic_write_json

    path = run_dir / "plan.json"
    if path.is_file():
        recorded = json.loads(path.read_text(encoding="utf-8")).get("digest")
        if recorded != plan.digest:
            raise RunRefused(
                f"{run_dir} holds the plan of another digest ({str(recorded)[:12]}); nothing was run."
            )
        return
    run_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, {"digest": plan.digest, "plan": plan.document}, indent=1)


def append_speed_row(run_dir: Path, row: dict[str, Any]) -> None:
    path = run_dir / "speed.csv"
    fresh = not path.is_file()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SPEED_COLUMNS, extrasaction="ignore")
        if fresh:
            writer.writeheader()
        writer.writerow(row)


# ---------------------------------------------------------------------------------------------------------- the run


@dataclass
class RunResult:
    code: int = EXIT_OK
    counts: dict[str, int] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)
    folder: Path | None = None


def _relative(path: str, run_dir: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(run_dir.resolve()))
    except ValueError:
        return str(path)


def run_chunks(
    plan: Plan,
    chunk_ids: Sequence[str],
    *,
    run_dir: Path,
    executor: Executor,
    retry: bool = False,
    max_minutes: float = 0.0,
    on_backend_change: Callable[[str], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    log: Callable[[str], None] = print,
    folder: Path | None = None,
) -> RunResult:
    """Run the pending jobs of the named chunks (the failed ones with ``retry``), recording every step in ``state.jsonl``.

    Rules: a job left ``running`` is state unknown and is listed, not run; a job with an outcome is kept; ``--max-minutes`` is
    checked between jobs, never mid-job; device loss, a timeout (the job stays ``running``) and three failures in a row stop it.
    """

    started = clock()
    write_plan_record(plan, run_dir)
    state = state_mod.StateFile(run_dir / "state.jsonl")
    jobs = plan.jobs_of(chunk_ids)
    keyed = [(job, plan.job_key(job)) for job in jobs]
    state.plan_jobs(
        {
            "key": key,
            "chunk": job.chunk,
            "checkpoint": job.checkpoint,
            "prompt": job.prompt,
            "seed_index": job.seed_index,
            "seed": job.seed,
        }
        for job, key in keyed
    )
    result = RunResult(folder=folder)
    latest = state.latest()
    unknown = [job for job, key in keyed if latest[key]["status"] == state_mod.RUNNING]
    for job in unknown:
        result.messages.append(
            f"state unknown (left running): {job.checkpoint} / {job.prompt} / seed {job.seed_index}; not run again "
            "until the owner decides (--release-unknown)"
        )
    todo = [
        (job, key) for job, key in keyed if state_mod.runnable(latest[key]["status"], retry=retry)
    ]
    log(
        f"{len(todo)} of {len(jobs)} jobs to run in {', '.join(chunk_ids)}"
        + (" (retrying failed ones)" if retry else "")
    )
    seen: set[str] = set()
    previous_backend, failures = "", 0
    for job, key in todo:
        if max_minutes and clock() - started >= max_minutes * 60:
            result.messages.append(
                f"--max-minutes {max_minutes:g} reached between jobs; run the same command again to resume"
            )
            result.code = EXIT_INCOMPLETE
            break
        mjob = model_job_for(plan, job, key=key)
        if mjob.backend != previous_backend:
            if on_backend_change is not None:
                on_backend_change(mjob.backend)
            previous_backend = mjob.backend
        cold = mjob.backend != FORGE or job.checkpoint not in seen
        seen.add(job.checkpoint)
        identity = {
            "chunk": job.chunk,
            "checkpoint": job.checkpoint,
            "prompt": job.prompt,
            "seed_index": job.seed_index,
            "seed": job.seed,
        }
        state.append(
            key,
            state_mod.RUNNING,
            **identity,
            prompt_sha256=job.prompt_sha256,
            caption_sha256=job.caption_sha256,
            cold=cold,
        )
        outcome = executor(mjob)
        error = outcome.error.lower()
        if outcome.status == "timeout":
            state.append(
                key,
                state_mod.RUNNING,
                **identity,
                note="timeout: the job's state is unknown",
                error=outcome.error[:300],
            )
            result.messages.append(
                f"STOP: {job.checkpoint} / {job.prompt} passed the job timeout; its state is unknown"
            )
            result.code = EXIT_STOPPED
            break
        status, extra = _settle(outcome, run_dir)
        record = {
            **identity,
            "error": outcome.error[:300],
            "wall_seconds": outcome.wall_seconds,
            **extra,
        }
        state.append(key, status, **record)
        append_speed_row(
            run_dir,
            {
                "key": key,
                **identity,
                "status": status,
                "backend": mjob.backend,
                "cold": "cold" if cold else "warm",
                "wall_seconds": outcome.wall_seconds,
                "vram_peak_mib": outcome.vram_peak_mib,
                "ram_available_min_gb": outcome.ram_available_min_gb,
                "pcie_width_min": outcome.pcie_width_min,
                "temp_peak_c": outcome.temp_peak_c,
                "x16": ""
                if outcome.pcie_width_min in ("", None)
                else ("yes" if int(outcome.pcie_width_min) >= 16 else "no"),
                "folder": _relative(str(folder), run_dir) if folder else "",
                "at": state_mod.now(),
            },
        )
        log(
            f"  {job.checkpoint} / {job.prompt} / seed {job.seed_index}: {status} ({outcome.wall_seconds} s)"
        )
        if any(marker in error for marker in DEVICE_LOSS):
            result.messages.append(
                f"STOP: GPU device-loss signal after {job.checkpoint} / {job.prompt}"
            )
            result.code = EXIT_STOPPED
            break
        failures = failures + 1 if status == state_mod.FAILED else 0
        if failures >= CONSECUTIVE_FAILURE_LIMIT:
            result.messages.append(f"STOP: {failures} failures in a row")
            result.code = EXIT_STOPPED
            break
    final = state.counts(key for _job, key in keyed)
    result.counts = final
    if result.code == EXIT_OK and (
        final[state_mod.FAILED] or final[state_mod.RUNNING] or final[state_mod.PENDING]
    ):
        result.code = EXIT_INCOMPLETE
    return result


def _settle(outcome: Outcome, run_dir: Path) -> tuple[str, dict[str, Any]]:
    """The state a finished (not timed out) job gets, and the fields that describe its picture."""

    if outcome.status == "refused":
        return state_mod.REFUSED, {}
    if outcome.status != "completed" or not outcome.output or not Path(outcome.output).is_file():
        return state_mod.FAILED, {}
    picture = Path(outcome.output)
    fields = {
        "output": _relative(str(picture), run_dir),
        "picture_sha256": file_sha256(picture),
        "bytes": picture.stat().st_size,
    }
    return (state_mod.BLOCKED if looks_like_flat_card(picture) else state_mod.DONE), fields


def chunk_selection(plan: Plan, text: str) -> list[str]:
    """``--chunk A1,B1a`` to chunk ids (case-insensitive); an unknown id refuses, so a typo never runs something else."""

    wanted = [part.strip() for part in text.split(",") if part.strip()]
    known = {c.upper(): c for c in plan.chunk_ids()}
    unknown = [w for w in wanted if w.upper() not in known]
    if not wanted or unknown:
        raise RunRefused(
            f"unknown chunk(s) {', '.join(unknown) or text!r}; the plan has {', '.join(plan.chunk_ids())}"
        )
    return [known[w.upper()] for w in wanted]
