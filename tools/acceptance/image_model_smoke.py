"""MODEL-AUDIT: one small image per offered image model, headless, through the canonical path.

For every checkpoint the Base Generation model list offers (the WebUI checkpoint folder, classified by the picker's own
header evidence, plus the Ideogram 4 and Qwen-Image entries that run on their own backend) this builds one txt2img job at
the model's own default size and recipe and runs it exactly as the application does:
``build_cli_njr`` (model policy and profile freezing) -> ``JobService.submit_njrs`` -> SQLite queue ->
``PipelineRunner.run_njr`` -> the image backend the NJR names (managed Forge, managed ComfyUI or the contained Diffusers
child) -> artifacts. There is no second compiler, queue, runner or process manager.

Same discipline as ``eval_suite_acceptance``: it refuses to run while the StableNew app is running or while a ComfyUI or
Forge it did not launch is serving the configured endpoint (never adopted, never stopped), starts the managed Forge only
through ``WebUIProcessManager`` and stops only what it started. It records per model wall time, peak VRAM, lowest free
host RAM, PCIe link width, the output path and the backend's own error. A failed model does not stop the run (a failure
is the finding); device loss, a job past ``--job-timeout-minutes`` (its state is then unknown) and three failures in a row
on one backend do.

    python -m tools.acceptance.image_model_smoke --dry-run                      # the plan; no GPU, no preflight
    python -m tools.acceptance.image_model_smoke --only z-image,qwen [--skip xl]  # run (GPU)

``--only`` and ``--skip`` take comma-separated, case-insensitive substrings of the label, model file, family or backend.
A model the picker blocks (missing dependency) is listed with the reason and is not dispatched unless
``--include-blocked`` is given, which records the backend's own error for it. Exit codes: 0 every dispatched model
produced an image, 1 a model failed, 2 device loss, 3 refused at preflight, 4 nothing to run, 5 stopped by a rule above.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

REPORTS_ROOT = "reports/image_model_smoke"
EXIT_OK, EXIT_JOB_FAILED, EXIT_DEVICE_LOSS, EXIT_REFUSED, EXIT_NOTHING, EXIT_STOPPED = range(6)
CONSECUTIVE_FAILURE_LIMIT = 3
#: A picture whose pixel values vary less than this (0-255 scale) is blank or one flat colour.
BLANK_STDDEV = 2.0
PROMPT = "a ceramic teapot on a wooden table, soft daylight, simple background"
SEED = 424242
#: Diffusers' contained child needs the whole GPU, so it runs first; ComfyUI releases its own process after a job;
#: the managed Forge (which keeps the checkpoint loaded) goes last.
BACKEND_ORDER = ("diffusers", "comfyui", "forge_webui")
_DEVICE_LOSS = (
    "device lost",
    "cuda error",
    "illegal memory access",
    "unspecified launch failure",
    "gpu is lost",
)

#: Rough seconds per image including the model load, by family. These are planning figures, not measurements: the
#: first real run replaces them (the report prints measured wall time per model).
ESTIMATE_SECONDS = {
    "sdxl": 60,
    "sd1": 35,
    "z_image": 90,
    "flux2_klein": 90,
    "qwen_image": 300,
    "ideogram": 420,
    "flux1": 120,
    "flux2_klein_base": 240,
    "other": 90,
}
#: The recipe for ordinary checkpoints: the frozen Pair-A sampler settings of the Forge acceptance (size reduced).
_ORDINARY = {
    "sdxl": {"width": 1024, "height": 1024, "steps": 20, "cfg_scale": 5.5, "clip_skip": 2},
    "sd1": {"width": 512, "height": 512, "steps": 20, "cfg_scale": 7.0, "clip_skip": 1},
}
#: A transformer-only file with no exact profile runs the recipe of its family (the compile warns; it never refuses).
#: Z-Image derivatives get the Turbo recipe (Euler / Beta, 9 steps, CFG 1): without a sampler the job ran Forge's default
#: sampler at CFG 7.5, and Forge then also needs the Qwen3-4B encoder and the FLUX.1 VAE (chosen by header evidence).
_BY_ARCHITECTURE = {
    "z_image_dit": (
        "z_image",
        {
            "width": 1024,
            "height": 1024,
            "steps": 9,
            "sampler": "Euler",
            "scheduler": "Beta",
            "cfg_scale": 1.0,
            "clip_skip": 1,
        },
    ),
    "flux2_dit": ("flux2_klein", {"width": 1024, "height": 1024, "steps": 4}),
}
#: A FLUX.2 Klein **Base** 9B is undistilled: the 4-step, CFG 1 recipe of the distilled 4B does not apply (the reference is
#: about 50 steps at guidance 4.0, PR-IMG-MODELS-151); 20 steps keeps the smoke short and is a recipe, not a quality claim.
_KLEIN_9B_RECIPE = {
    "width": 1024,
    "height": 1024,
    "steps": 20,
    "sampler": "Euler",
    "scheduler": "Beta",
    "cfg_scale": 4.0,
    "clip_skip": 1,
}


@dataclass(frozen=True)
class ModelJob:
    label: str
    model: str
    display: str
    family: str
    backend: str
    width: int
    height: int
    steps: int
    #: The recipe's sampler fields (only ordinary checkpoints set them; a profile's compile policy owns the rest).
    sampler: str = ""
    scheduler: str = ""
    cfg_scale: float = 0.0
    clip_skip: int = 0
    profile: str = ""
    #: Why it is not dispatched by default (the picker's block, or no recipe), else empty.
    blocked: str = ""
    #: The picker's N1 warning: it runs, and the warning is recorded.
    warning: str = ""
    estimate_seconds: int = 90

    @property
    def runnable(self) -> bool:
        return not self.blocked


@dataclass
class SmokeRow:
    job: ModelJob
    status: str = "not_dispatched"
    wall_seconds: float | str = ""
    vram_peak_mib: Any = ""
    ram_available_min_gb: Any = ""
    pcie_width_min: Any = ""
    output: str = ""
    error: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


# ----------------------------------------------------------------------------------------------------------- plan


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "model"


def install_lookups() -> None:
    """The application's startup family lookups, so new work is stamped as it is in the app (no model is hashed)."""

    from src.main import _install_image_family_lookups

    _install_image_family_lookups()


def _policy_recipe(model: str) -> tuple[Any, int, int, int]:
    """``(policy, width, height, steps)`` from the model's own policy, as the GUI projection offers them."""

    from src.image_backends.model_policy import resolve_model_policy

    policy = resolve_model_policy(model)
    geometry = policy.control("geometry")
    listed = tuple(geometry.allowed or geometry.offered or ())
    width, height = listed[0] if listed else (1024, 1024)
    steps_control = policy.control("steps")
    steps = steps_control.value if isinstance(steps_control.value, int) else 20
    return policy, int(width), int(height), int(steps)


def _backend_for(model: str) -> str:
    from src.image_backends.image_backend_types import FORGE_IMAGE_BACKEND_ID
    from src.image_backends.model_backend_routing import required_backend_for_model

    return required_backend_for_model(model) or FORGE_IMAGE_BACKEND_ID


def _flux1_profile_for_row(row: dict[str, Any]) -> Any:
    """The FLUX.1 family profile the row's own header selects (transformer-only dev or schnell), else ``None``."""

    from src.image_backends.forge_flux1_profile import flux1_profile_for_variant

    variant = row.get("variant")
    return flux1_profile_for_variant((str(variant[0]), bool(variant[1]))) if variant else None


def _is_klein_9b(row: dict[str, Any]) -> bool:
    from src.assets.flux_variant import VARIANT_FLUX2_KLEIN_9B

    variant = row.get("variant")
    return bool(variant) and variant[0] == VARIANT_FLUX2_KLEIN_9B and not variant[1]


def _no_recipe_reason(row: dict[str, Any], architecture: str) -> str:
    """Why a layout has no recipe: a layout the pinned runtimes do not contain is said so, not "no recipe"."""

    declared = str(row.get("declared") or "")
    if architecture == "unrecognized_dit":
        return (
            "unsupported layout: the pinned Forge and Comfy have no loader for this transformer"
            + (f" (its metadata declares '{declared}')" if declared else "")
            + "; nothing in StableNew can run it"
        )
    return f"no recipe for this file layout ({architecture or row.get('role') or 'unrecognised'})"


def _job_for_picker_row(row: dict[str, Any]) -> ModelJob | None:
    model, architecture = str(row["name"]), str(row.get("architecture") or "")
    block, warning = str(row.get("block") or ""), str(row.get("warning") or "")
    if not block and row.get("hidden"):
        block = f"hidden by the model list by default ({row['hidden']})"
    base = {
        "label": slug(model),
        "model": model,
        "display": row.get("file") or model,
        "warning": warning,
    }
    if row.get("excluded"):
        return None
    flux1 = _flux1_profile_for_row(row)
    if flux1 is not None:
        # A standalone FLUX.1 transformer, recognised from its own header (the registry snapshot of a CLI process is empty).
        return ModelJob(
            **base,
            family="flux1",
            backend=_backend_for(model),
            width=flux1.geometries[0][0],
            height=flux1.geometries[0][1],
            steps=flux1.steps,
            profile=f"{flux1.profile_id} v{flux1.version}",
            blocked=block,
            estimate_seconds=ESTIMATE_SECONDS["flux1"],
        )
    policy, width, height, steps = _policy_recipe(model)
    family = str(row.get("family") or "")
    if policy.profile_ref is not None:
        key = "z_image" if policy.family == "z_image" else policy.family
        return ModelJob(
            **base,
            family=key,
            backend=_backend_for(model),
            width=width,
            height=height,
            steps=steps,
            profile=f"{policy.profile_ref.get('id')} v{policy.profile_ref.get('version')}",
            blocked=block,
            estimate_seconds=ESTIMATE_SECONDS.get(key, ESTIMATE_SECONDS["other"]),
        )
    if family in _ORDINARY:
        recipe = _ORDINARY[family]
        return ModelJob(
            **base,
            family=family,
            backend=_backend_for(model),
            width=recipe["width"],
            height=recipe["height"],
            steps=recipe["steps"],
            sampler="Euler a",
            scheduler="Karras",
            cfg_scale=recipe["cfg_scale"],
            clip_skip=recipe["clip_skip"],
            blocked=block,
            estimate_seconds=ESTIMATE_SECONDS[family],
        )
    if architecture in _BY_ARCHITECTURE:
        key, recipe = _BY_ARCHITECTURE[architecture]
        if _is_klein_9b(row):
            key, recipe = "flux2_klein_base", _KLEIN_9B_RECIPE
        return ModelJob(
            **base,
            family=key,
            backend=_backend_for(model),
            width=recipe["width"],
            height=recipe["height"],
            steps=recipe["steps"],
            sampler=str(recipe.get("sampler", "")),
            scheduler=str(recipe.get("scheduler", "")),
            cfg_scale=float(recipe.get("cfg_scale", 0.0)),
            clip_skip=int(recipe.get("clip_skip", 0)),
            blocked=block,
            estimate_seconds=ESTIMATE_SECONDS[key],
        )
    if architecture == "qwen_image_dit":
        from src.image_backends.comfy_qwen_image_profile import (
            LATEST_QWEN_IMAGE_20B_FP8_PROFILE as qwen,
        )

        return ModelJob(
            **base,
            family="qwen_image",
            backend=_backend_for(model),
            width=qwen.geometries[0][0],
            height=qwen.geometries[0][1],
            steps=qwen.steps,
            profile=f"{qwen.profile_id} v{qwen.version}",
            blocked=block,
            estimate_seconds=ESTIMATE_SECONDS["qwen_image"],
        )
    return ModelJob(
        **base,
        family="other",
        backend=_backend_for(model),
        width=1024,
        height=1024,
        steps=20,
        blocked=block or _no_recipe_reason(row, architecture),
        estimate_seconds=ESTIMATE_SECONDS["other"],
    )


def _jobs_for_offers(offers: Iterable[tuple[str, str]], taken: set[str]) -> list[ModelJob]:
    jobs: list[ModelJob] = []
    for display, model in offers:
        if model in taken:
            continue
        policy, width, height, steps = _policy_recipe(model)
        family = "ideogram" if "ideogram" in policy.policy_id else "qwen_image"
        profile = policy.profile_ref or {}
        jobs.append(
            ModelJob(
                label=slug(display),
                model=model,
                display=display,
                family=family,
                backend=_backend_for(model),
                width=width,
                height=height,
                steps=steps,
                profile=f"{profile.get('id')} v{profile.get('version')}" if profile else "",
                estimate_seconds=ESTIMATE_SECONDS[family],
            )
        )
    return jobs


def unoffered_reasons() -> dict[str, tuple[str, str]]:
    """``model -> (display name, why the model list does not offer it)`` for the own-backend models not installed."""

    reasons: dict[str, tuple[str, str]] = {}
    try:
        from src.image_backends.diffusers_ideogram4_profile import (
            IDEOGRAM4_PROFILE_LATEST as ideogram,
        )
        from src.image_backends.diffusers_readiness import check_installation

        status = check_installation()
        if not status.ready:
            reasons[ideogram.model_name] = (ideogram.display_name, "; ".join(status.reasons))
    except Exception as exc:  # noqa: BLE001 - an unreadable install is reported, never fatal
        reasons["ideogram"] = (
            "Ideogram 4",
            f"installation unreadable: {type(exc).__name__}: {exc}",
        )
    try:
        from src.image_backends.comfy_image_readiness import check_installation as comfy_check
        from src.image_backends.comfy_image_readiness import comfy_model_folders
        from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_PROFILES

        folders = comfy_model_folders()
        for profile in QWEN_IMAGE_PROFILES:
            status = comfy_check(profile, folders=folders)
            if not status.ready:
                reasons[profile.model_name] = (profile.display_name, "; ".join(status.problems))
    except Exception as exc:  # noqa: BLE001
        reasons["qwen"] = (
            "Qwen-Image 2.1",
            f"ComfyUI folders unreadable: {type(exc).__name__}: {exc}",
        )
    return reasons


def _jobs_for_unoffered(reasons: dict[str, tuple[str, str]], taken: set[str]) -> list[ModelJob]:
    jobs: list[ModelJob] = []
    for model, (display, why) in reasons.items():
        if model in taken:
            continue
        try:
            _policy, width, height, steps = _policy_recipe(model)
            backend = _backend_for(model)
        except Exception:  # noqa: BLE001 - no policy for an unreadable entry: list it blocked at defaults
            width, height, steps, backend = 1024, 1024, 20, "unknown"
        family = "ideogram" if "ideogram" in model.lower() else "qwen_image"
        jobs.append(
            ModelJob(
                label=slug(display),
                model=model,
                display=display,
                family=family,
                backend=backend,
                width=width,
                height=height,
                steps=steps,
                blocked=f"not offered in the model list: {why}",
                estimate_seconds=ESTIMATE_SECONDS[family],
            )
        )
    return jobs


def build_plan(
    pickers: Sequence[dict[str, Any]],
    offers: Iterable[tuple[str, str]] = (),
    unoffered: dict[str, tuple[str, str]] | None = None,
) -> list[ModelJob]:
    """The plan: one job per offered model, ordered by backend then name. Pure given its inputs (offline)."""

    jobs = [job for row in pickers if (job := _job_for_picker_row(row)) is not None]
    jobs += _jobs_for_offers(offers, {job.model for job in jobs})
    jobs += _jobs_for_unoffered(unoffered or {}, {job.model for job in jobs})
    labels: Counter[str] = Counter()
    unique: list[ModelJob] = []
    for job in jobs:
        labels[job.label] += 1
        unique.append(
            job if labels[job.label] == 1 else _relabel(job, f"{job.label}-{labels[job.label]}")
        )
    order = {backend: index for index, backend in enumerate(BACKEND_ORDER)}
    return sorted(unique, key=lambda j: (order.get(j.backend, len(order)), j.family, j.label))


def _relabel(job: ModelJob, label: str) -> ModelJob:
    return ModelJob(**{**asdict(job), "label": label})


def select(
    jobs: Sequence[ModelJob], only: Sequence[str] = (), skip: Sequence[str] = ()
) -> list[ModelJob]:
    def hit(job: ModelJob, words: Sequence[str]) -> bool:
        text = f"{job.label} {job.model} {job.display} {job.family} {job.backend}".lower()
        return any(word in text for word in words)

    wanted = [w.strip().lower() for chunk in only for w in chunk.split(",") if w.strip()]
    unwanted = [w.strip().lower() for chunk in skip for w in chunk.split(",") if w.strip()]
    return [j for j in jobs if (not wanted or hit(j, wanted)) and not hit(j, unwanted)]


def dry_run_text(jobs: Sequence[ModelJob], *, include_blocked: bool = False) -> str:
    dispatched = [j for j in jobs if j.runnable or include_blocked]
    lines = ["Image model smoke plan (no GPU used)", ""]
    for number, job in enumerate(jobs, start=1):
        state = (
            "RUN" if job.runnable else ("RUN (blocked, recorded)" if include_blocked else "BLOCKED")
        )
        extras = [f"profile {job.profile}"] if job.profile else []
        if job.sampler:
            extras.append(
                f"{job.sampler}/{job.scheduler} cfg {job.cfg_scale:g} clip skip {job.clip_skip}"
            )
        if job.warning:
            extras.append("N1 warning: " + job.warning[:80])
        if job.blocked:
            extras.append("why: " + job.blocked[:110])
        lines.append(
            f"{number:3d}. {state:<7} {job.backend:<12} {job.family:<11} {job.width}x{job.height} {job.steps:>2} steps"
            f" | {job.display} | " + " | ".join(extras)
        )
    seconds = sum(j.estimate_seconds for j in dispatched)
    by_backend = Counter(j.backend for j in dispatched)
    lines += [
        "",
        f"{len(jobs)} models planned, {len(dispatched)} would be dispatched, "
        f"{len(jobs) - len(dispatched)} blocked by the picker or without a recipe.",
        "By backend: " + ", ".join(f"{b} {by_backend[b]}" for b in BACKEND_ORDER if by_backend[b]),
        f"Estimated time (planning figures, not measured): {seconds // 3600} h {seconds % 3600 // 60:02d} min "
        f"for {len(dispatched)} images, plus managed-runtime start and stop.",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------------ the job


def freeze_njr(
    job: ModelJob,
    output_dir: Path,
    *,
    prompt: str = PROMPT,
    seed: int = SEED,
    negative_prompt: str = "",
    run_name: str = "",
    adetailer: dict[str, Any] | None = None,
) -> Any:
    """The immutable NJR for one smoke job, built by the same ``build_cli_njr`` the Forge acceptances use.

    The smoke's own teapot prompt, seed and empty negative are the defaults; a caller with its own prompt (IMG-BAKEOFF)
    passes them here instead of building a second freezer. ``adetailer`` is that stage's section; it adds the stage.
    """

    from dataclasses import replace

    from src.pipeline.cli_njr_builder import build_cli_njr
    from tools.acceptance.img_forge_100_acceptance import _frozen_policy

    policy = _frozen_policy({}, adetailer_enabled=adetailer is not None)
    section: dict[str, Any] = {
        "model": job.model,
        "steps": job.steps,
        "seed": seed,
        "width": job.width,
        "height": job.height,
        "negative_prompt": negative_prompt,
        "batch_size": 1,
        "n_iter": 1,
        "enable_hr": False,
        "prompt_optimizer": {"enabled": False},
        **{
            key: policy[key]
            for key in (
                "global_positive_prompt",
                "global_negative_prompt",
                "global_prompt_policy_source",
            )
        },
    }
    if job.sampler:
        section.update(
            sampler_name=job.sampler,
            scheduler=job.scheduler,
            cfg_scale=job.cfg_scale,
            clip_skip=job.clip_skip,
            vae="Automatic",
        )
    njr = build_cli_njr(
        prompt=prompt,
        config={
            "txt2img": section,
            "pipeline": policy["pipeline"],
            **({"adetailer": adetailer} if adetailer is not None else {}),
        },
        batch_size=1,
        run_name=(run_name or f"smoke-{job.label}-{int(time.time())}")[:96],
    )
    return replace(njr, output_plan=replace(njr.output_plan, base_output_dir=str(output_dir)))


def image_problem(path: str | Path) -> str:
    """Why a written picture is not an image worth counting (blank, solid colour, unreadable), else ``""``.

    A VAE that overflows (an fp16 SDXL VAE) or a sampler that diverges writes a black or flat picture and the job still
    completes, so "completed" alone would hide it. The check is the spread of the pixel values, nothing about taste.
    """

    from PIL import Image, ImageStat

    try:
        with Image.open(path) as image:
            spread = max(ImageStat.Stat(image.convert("RGB")).stddev)
    except (OSError, ValueError) as exc:
        return f"the output is not a readable image ({type(exc).__name__}: {exc})"[:200]
    return f"the picture looks blank (pixel std dev {spread:.2f})" if spread < BLANK_STDDEV else ""


def format_table(rows: Sequence[SmokeRow]) -> str:
    columns = (
        "label",
        "backend",
        "status",
        "wall_seconds",
        "vram_peak_mib",
        "ram_available_min_gb",
        "pcie_width_min",
        "output",
        "error",
    )
    cells = [list(columns)]
    for row in rows:
        values = {**asdict(row.job), **{k: v for k, v in asdict(row).items() if k != "job"}}
        cells.append([str(values.get(column, ""))[:70] for column in columns])
    widths = [max(len(line[i]) for line in cells) for i in range(len(columns))]
    return "\n".join(
        "  ".join(c.ljust(w) for c, w in zip(line, widths, strict=True)).rstrip() for line in cells
    )


def write_reports(rows: Sequence[SmokeRow], reports_dir: Path, evidence: dict[str, Any]) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    columns = (
        "label",
        "model",
        "backend",
        "family",
        "width",
        "height",
        "steps",
        "status",
        "wall_seconds",
        "vram_peak_mib",
        "ram_available_min_gb",
        "pcie_width_min",
        "output",
        "error",
    )
    with (reports_dir / "smoke_table.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for row in rows:
            values = {**asdict(row.job), **{k: v for k, v in asdict(row).items() if k != "job"}}
            writer.writerow([values.get(column, "") for column in columns])
    (reports_dir / "smoke_table.txt").write_text(format_table(rows) + "\n", encoding="utf-8")
    evidence["rows"] = [
        {**asdict(row.job), **{k: v for k, v in asdict(row).items() if k != "job"}} for row in rows
    ]
    (reports_dir / "acceptance.json").write_text(
        json.dumps(evidence, indent=2, default=str), encoding="utf-8"
    )


# ------------------------------------------------------------------------------------------------------ the run


Executor = Callable[[ModelJob], SmokeRow]


def run_plan(
    jobs: Sequence[ModelJob],
    execute: Executor,
    *,
    include_blocked: bool = False,
    on_backend_change: Callable[[str], None] | None = None,
) -> tuple[list[SmokeRow], int]:
    """Dispatch in plan order. Returns ``(rows, exit code)``; a skipped model keeps ``not_dispatched`` with its reason."""

    rows: list[SmokeRow] = []
    code, failures, current = EXIT_OK, 0, ""
    stopped = ""
    backend_skipped: dict[str, str] = {}
    for job in jobs:
        if stopped:
            rows.append(SmokeRow(job, error=f"not dispatched: {stopped}"))
            continue
        if job.backend in backend_skipped:
            rows.append(SmokeRow(job, error=f"not dispatched: {backend_skipped[job.backend]}"))
            continue
        if not job.runnable and not include_blocked:
            rows.append(SmokeRow(job, status="blocked", error=job.blocked))
            continue
        if job.backend != current:
            current, failures = job.backend, 0
            if on_backend_change is not None:
                on_backend_change(current)
        row = execute(job)
        rows.append(row)
        if row.status == "completed":
            failures = 0
            continue
        code = max(code, EXIT_JOB_FAILED)
        failures += 1
        if any(marker in row.error.lower() for marker in _DEVICE_LOSS):
            code, stopped = EXIT_DEVICE_LOSS, f"GPU device-loss signal after {job.label}"
        elif row.status == "timeout":
            code, stopped = (
                EXIT_STOPPED,
                f"{job.label} passed the job timeout; its state is unknown",
            )
        elif failures >= CONSECUTIVE_FAILURE_LIMIT:
            # Only the rest of this backend is skipped; the next backend still runs.
            backend_skipped[current] = f"{failures} consecutive failures on {current}"
            code = max(code, EXIT_STOPPED)
    return rows, code


def refusals(state: dict[str, Any], gui_running: bool) -> list[str]:
    from tools.acceptance.eval_suite_acceptance import refusals as base

    return base(state, gui_running)


class _Real:
    """The real executor: the production stack, the managed Forge started only when the first Forge model needs it."""

    def __init__(self, reports: Path, timeout_seconds: float) -> None:
        from tools.acceptance.img_forge_120_default_acceptance import (
            DefaultManagedRuntime,
            build_default_stack,
        )

        self.reports = reports
        self.timeout = timeout_seconds
        self.runtime: Any = None
        self.runtime_cls = DefaultManagedRuntime
        self.stack = build_default_stack(reports / "state", reports / "output")
        self.stop_reason = ""

    def on_backend_change(self, backend: str) -> None:
        if backend == "forge_webui" and self.runtime is None:
            self.runtime = self.runtime_cls()
            self.runtime.start()

    def freeze(self, job: ModelJob) -> Any:
        """The NJR for ``job``; a subclass with its own prompts (IMG-BAKEOFF) overrides only this."""

        return freeze_njr(job, self.reports / "output")

    def __call__(self, job: ModelJob) -> SmokeRow:
        from src.controller.submission_policy_v26 import SubmissionPolicy
        from tools.acceptance.eval_suite_acceptance import PcieWatch
        from tools.acceptance.img_forge_100_acceptance import (
            AmbiguousDispatch,
            _artifacts,
            _await_terminal,
        )
        from tools.qualification.vid110.monitor import ResourceSampler

        row = SmokeRow(job, status="failed")
        started = time.monotonic()
        try:
            njr = self.freeze(job)
            with (
                PcieWatch() as pcie,
                ResourceSampler(log_path=self.reports / f"telemetry_{job.label}.csv") as sampler,
            ):
                self.stack.service.submit_njrs([njr], SubmissionPolicy(start_when_idle=True))
                entry = _await_terminal(self.stack.repository, njr.job_id, self.timeout)
            row.wall_seconds = round(time.monotonic() - started, 1)
            peaks = sampler.peaks.as_dict()
            row.vram_peak_mib = peaks.get("vram_peak_mib", "")
            row.ram_available_min_gb = peaks.get("ram_available_min_gb", "")
            row.extra["temp_peak_c"] = peaks.get("temp_peak_c", "")
            row.pcie_width_min = pcie.as_dict().get("width_min", "")
            row.status = entry.status.value
            row.error = str(entry.error_message or "")[:600]
            found = _artifacts(entry.result)
            row.output = found[0]["path"] if found else ""
            if row.status == "completed" and not found:
                row.status, row.error = "failed", "completed with no readable image artifact"
            elif row.status == "completed" and (problem := image_problem(row.output)):
                row.status, row.error = "failed", problem
        except AmbiguousDispatch as exc:
            row.status, row.error, row.wall_seconds = (
                "timeout",
                str(exc),
                round(time.monotonic() - started, 1),
            )
        except Exception as exc:  # noqa: BLE001 - a model that cannot even be frozen is the finding
            row.error = f"{type(exc).__name__}: {exc}"[:600]
            row.wall_seconds = round(time.monotonic() - started, 1)
        return row

    def close(self) -> list[str]:
        errors: list[str] = []
        for name, action in (
            ("service.stop", lambda: self.stack.service.stop()),
            ("repository.close", lambda: self.stack.repository.close()),
            ("forge.stop", lambda: self.runtime.stop() if self.runtime is not None else None),
            ("comfy.stop", _stop_owned_comfy),
        ):
            try:
                action()
            except Exception as exc:  # noqa: BLE001 - one failed step must not skip the rest
                errors.append(f"{name}: {type(exc).__name__}: {exc}"[:300])
        return errors


def _stop_owned_comfy() -> None:
    from src.video.comfy_process_manager import get_global_comfy_process_manager

    manager = get_global_comfy_process_manager()
    if manager is not None and manager.owns_process:
        manager.stop()


# ------------------------------------------------------------------------------------------------ command line


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the plan and the estimate; no GPU, no preflight",
    )
    parser.add_argument(
        "--only", action="append", default=[], help="comma-separated substrings; run only these"
    )
    parser.add_argument(
        "--skip", action="append", default=[], help="comma-separated substrings; leave these out"
    )
    parser.add_argument(
        "--include-blocked",
        action="store_true",
        help="also dispatch picker-blocked models (records the error)",
    )
    parser.add_argument(
        "--job-timeout-minutes",
        type=float,
        default=15.0,
        help="a job past this stops the run (default 15)",
    )
    parser.add_argument(
        "--webui-root", default="", help="WebUI/Forge folder (default: the saved webui_workdir)"
    )
    parser.add_argument(
        "--reports-dir", default="", help=f"evidence folder (default {REPORTS_ROOT}/<time>)"
    )
    return parser


def _webui_root(value: str) -> Path | None:
    if value:
        return Path(value)
    from src.utils.config import ConfigManager

    saved = str(ConfigManager().load_settings().get("webui_workdir") or "").strip()
    return Path(saved) if saved else None


def install_picker_variants(pickers: Sequence[dict[str, Any]]) -> None:
    """Stamp FLUX.1 profiles from the picker's own header evidence.

    The application reads the registry's persisted snapshot; a CLI process has none (it is built asynchronously by the
    app), so a checkpoint installed after that snapshot was written had no recorded layout and compiled without its
    profile. The picker reads each header directly, so the compiler is given that answer for the names it lists.
    """

    from src.image_backends.forge_flux1_profile import install_variant_lookup

    table = {
        str(row["name"]): (str(row["variant"][0]), bool(row["variant"][1]))
        for row in pickers
        if row.get("variant")
    }
    previous: list[Any] = [None]

    def lookup(name: str) -> tuple[str, bool] | None:
        # The picker lists a file by its stem; a job may name it with the extension (``x.gguf``) or a hash suffix.
        bare = name.split(" [", 1)[0]
        stem = bare.rsplit(".", 1)[0] if bare.lower().endswith((".gguf", ".safetensors")) else bare
        found = table.get(name) or table.get(bare) or table.get(stem)
        return found or (previous[0](name) if previous[0] is not None else None)

    previous[0] = install_variant_lookup(lookup)


def load_plan(args: argparse.Namespace) -> list[ModelJob]:
    from src.image_backends.model_backend_routing import offered_backend_models
    from tools.diagnostics.model_file_audit import checkpoint_pickers

    install_lookups()
    root = _webui_root(args.webui_root)
    pickers = checkpoint_pickers(root) if root is not None and (root / "models").is_dir() else []
    install_picker_variants(pickers)
    return select(
        build_plan(pickers, offered_backend_models(), unoffered_reasons()), args.only, args.skip
    )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    jobs = load_plan(args)
    if args.dry_run:
        print(dry_run_text(jobs, include_blocked=args.include_blocked))
        return EXIT_OK
    if not any(job.runnable or args.include_blocked for job in jobs):
        print("STOP: nothing to run after --only/--skip and the picker blocks.")
        return EXIT_NOTHING

    from tools.acceptance import vid190_queue_recycling_acceptance as harness
    from tools.acceptance.eval_suite_acceptance import gui_is_running

    reports_dir = Path(
        args.reports_dir or f"{REPORTS_ROOT}/{datetime.now():%Y%m%d_%H%M%S}"
    ).resolve()
    if reports_dir.exists() and any(reports_dir.iterdir()):
        print(f"STOP: {reports_dir} already holds evidence; choose a new --reports-dir.")
        return EXIT_REFUSED
    state = harness.preflight()
    print(json.dumps(state, indent=2))
    problems = refusals(state, gui_is_running())
    if problems:
        print("STOP:\n" + "\n".join(f"  - {problem}" for problem in problems))
        return EXIT_REFUSED
    reports_dir.mkdir(parents=True, exist_ok=True)
    real = _Real(reports_dir, args.job_timeout_minutes * 60)
    evidence: dict[str, Any] = {
        "preflight": state,
        "prompt": PROMPT,
        "seed": SEED,
        "plan": [asdict(j) for j in jobs],
    }
    rows: list[SmokeRow] = []
    code = EXIT_JOB_FAILED
    try:
        rows, code = run_plan(
            jobs,
            real,
            include_blocked=args.include_blocked,
            on_backend_change=real.on_backend_change,
        )
    except BaseException as exc:
        evidence["aborted"] = f"{type(exc).__name__}: {exc}"[:500]
        raise
    finally:
        evidence["teardown_errors"] = real.close()
        write_reports(rows, reports_dir, evidence)
    print(format_table(rows))
    print(f"evidence: {reports_dir / 'acceptance.json'}")
    return code


if __name__ == "__main__":
    sys.exit(main())
