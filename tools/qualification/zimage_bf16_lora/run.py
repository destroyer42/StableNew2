"""Run the eight pictures on one managed Forge, on the canonical path, and record what the pass rule needs.

``JobService.submit_njrs`` -> the study's own SQLite queue -> the single-node runner -> ``PipelineRunner.run_njr``.
Pictures are submitted one at a time so each has its own time, VRAM / host-RAM sample and slice of Forge's log. Resource
numbers are recorded, never a stop; the run stops early only on out-of-memory, device loss or the job timeout. Nothing
here adopts, kills or restarts a process: the guards only refuse, and Forge is started and stopped through
``WebUIProcessManager``.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

from src.utils.atomic_io import atomic_write_json
from tools.qualification.char_lib_cls1.run import DEVICE_LOSS, wait_for_checkpoint
from tools.qualification.zimage_bf16_lora import plan as plan_mod
from tools.qualification.zimage_img2img.run import outcome

JOB_TIMEOUT_SECONDS = 900.0
OUT_OF_MEMORY = ("out of memory", "outofmemory", "not enough memory", "failed to allocate")
FAILURE_MARKERS = (*OUT_OF_MEMORY, *DEVICE_LOSS)
#: Forge's rich logger prefixes continuation lines with a source tag; a record may wrap over several lines.
_LORA_RECORD = re.compile(r"(?=\[LORA\])")
_SOURCE_TAG = re.compile(r"\b\w+\.py :: (?:INFO|WARNING|ERROR|DEBUG)\b")


def failure_lines(text: str) -> list[str]:
    """The lines of ``text`` that report out-of-memory or device loss."""

    return [
        line.strip()[:300]
        for line in str(text or "").splitlines()
        if any(marker in line.lower() for marker in FAILURE_MARKERS)
    ]


def lora_records(lines: Sequence[str]) -> list[str]:
    """Forge's ``[LORA] ...`` records among ``lines``, wrapped lines joined."""

    text = re.sub(r"\s+", " ", _SOURCE_TAG.sub(" ", " ".join(lines)))
    return [part.strip()[:300] for part in _LORA_RECORD.split(text) if part.startswith("[LORA]")]


class ForgeLog:
    """The owned Forge's stdout and stderr files; ``since(mark())`` is what one picture added to them."""

    def __init__(self, paths: Callable[[], Sequence[Path]]) -> None:
        self._paths = paths

    def paths(self) -> list[Path]:
        return [path for path in self._paths() if path.is_file()]

    def mark(self) -> dict[Path, int]:
        return {path: path.stat().st_size for path in self.paths()}

    def since(self, mark: Mapping[Path, int]) -> list[str]:
        lines: list[str] = []
        for path in self.paths():
            start = mark.get(path, 0)
            with path.open("rb") as handle:
                if path.stat().st_size >= start:  # a smaller file was rotated: read it whole
                    handle.seek(start)
                lines += handle.read().decode("utf-8", errors="replace").splitlines()
        return lines

    def keep(self, folder: Path) -> list[str]:
        """Copy the whole logs into the study (the manager prunes its own after a few launches)."""

        folder.mkdir(parents=True, exist_ok=True)
        return [shutil.copy2(path, folder / path.name).name for path in self.paths()]


def mean_difference(path: str, control: str) -> float | None:
    """Mean absolute difference per RGB channel (0 to 255); ``None`` when the two cannot be compared."""

    try:
        with Image.open(path) as left, Image.open(control) as right:
            if left.size != right.size:
                return None
            difference = ImageChops.difference(left.convert("RGB"), right.convert("RGB"))
            return round(sum(ImageStat.Stat(difference).mean) / 3.0, 3)
    except (OSError, ValueError):
        return None


def _evidence(entry: Any) -> dict[str, Any]:
    """The backend's own record of the job: the profile it ran under and what it saw of each LoRA."""

    variants = (entry.result or {}).get("variants") or []
    for variant in variants:
        found = (variant.get("image_backend_metadata") or {}).get("zimage_profile")
        if found:
            return {
                "model_profile": found.get("model_profile"),
                "loras": [
                    {key: item.get(key) for key in ("name", "requested_weight", "served")}
                    for item in found.get("loras") or []
                ],
            }
    return {}


def _lora_observations(lines: Sequence[str], loras: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    from src.image_backends.forge_klein_lora import observe_lora_consumption

    return {lora["name"]: observe_lora_consumption(lines, lora["name"]) for lora in loras}


def run_pictures(
    folder: Path,
    pairs: Sequence[tuple[plan_mod.Picture, Any]],
    descriptions: Mapping[str, Mapping[str, Any]],
    *,
    plan_sha: str,
    stack: Any,
    sampler_factory: Callable[[Path], Any],
    forge_log: ForgeLog,
    timeout_seconds: float = JOB_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Submit each picture once and record it. ``results.json`` is rewritten after every picture."""

    from src.controller.submission_policy_v26 import SubmissionPolicy
    from tools.acceptance.img_forge_100_acceptance import _await_terminal

    rows: list[dict[str, Any]] = []
    document: dict[str, Any] = {"plan_sha256": plan_sha, "complete": False, "pictures": rows}

    def save() -> None:
        atomic_write_json(folder / "results.json", document, indent=1)

    atomic_write_json(folder / "submitted.json", {"plan_sha256": plan_sha}, indent=1)
    save()
    for picture, record in pairs:
        row: dict[str, Any] = dict(descriptions[picture.job_id])
        mark = forge_log.mark()
        sampler = sampler_factory(folder / "telemetry" / f"{picture.job_id}.csv")
        try:
            with sampler:
                stack.service.submit_njrs([record], SubmissionPolicy(start_when_idle=True))
                entry = _await_terminal(stack.repository, record.job_id, timeout_seconds)
            row.update(outcome(entry, row["size"]))
            row["evidence"] = _evidence(entry)
        except Exception as error:  # noqa: BLE001 - a timeout or a lost runtime ends the run, on record
            row.update(status="not_finished", error=f"{type(error).__name__}: {error}")
        row["peaks"] = sampler.peaks.as_dict()
        lines = forge_log.since(mark)
        row["forge_lora_records"] = lora_records(lines)
        row["forge_lora_observed"] = _lora_observations(lines, row["loras"])
        row["memory_or_device_errors"] = failure_lines("\n".join([row.get("error", ""), *lines]))
        rows.append(row)
        save()
        if row["status"] == "not_finished" or row["memory_or_device_errors"]:
            return document  # never submit more work to a runtime in this state
    document["complete"] = True
    save()
    return document


def _default_log(runtime: Any) -> ForgeLog:
    tail = runtime.manager.get_recent_output_tail(max_lines=1)
    paths = [Path(tail[key]) for key in ("stdout_log_path", "stderr_log_path") if tail.get(key)]
    return ForgeLog(lambda: paths)


def execute(
    folder: Path,
    pairs: Sequence[tuple[plan_mod.Picture, Any]],
    descriptions: Mapping[str, Mapping[str, Any]],
    *,
    plan_sha: str,
    runtime: Any = None,
    stack_builder: Callable[[Path, Path], Any] | None = None,
    log_factory: Callable[[Any], ForgeLog] = _default_log,
    sampler_factory: Callable[[Path], Any] | None = None,
) -> dict[str, Any]:
    """One managed Forge for the whole run: start, wait for the checkpoint, run, stop the owned process only."""

    from src.utils.checkpoint_identity import checkpoint_key

    if runtime is None:
        from tools.acceptance.img_forge_120_default_acceptance import DefaultManagedRuntime

        runtime = DefaultManagedRuntime()  # refuses a configuration that is not managed Forge
    if stack_builder is None:
        from tools.acceptance.img_forge_120_default_acceptance import build_default_stack

        stack_builder = build_default_stack
    if sampler_factory is None:
        from tools.qualification.vid110.monitor import ResourceSampler

        def sampler_factory(path: Path) -> Any:
            return ResourceSampler(log_path=path)

    folder.mkdir(parents=True, exist_ok=True)
    forge_log = ForgeLog(lambda: [])
    stack = None
    document: dict[str, Any] = {}
    try:
        runtime.start()  # holds the application lock, so the app must be closed
        forge_log = log_factory(runtime)
        stack = stack_builder(folder / "state", folder / "output")
        wait_for_checkpoint(
            stack.client.get_models, plan_mod.PROFILE.transformer.filename, key=checkpoint_key
        )
        document = run_pictures(
            folder,
            pairs,
            descriptions,
            plan_sha=plan_sha,
            stack=stack,
            sampler_factory=sampler_factory,
            forge_log=forge_log,
        )
    finally:
        if stack is not None:
            stack.service.stop()
            stack.repository.close()
        stopped = runtime.stop()
        kept = forge_log.keep(folder / "forge_logs")
        atomic_write_json(folder / "runtime.json", {"stop": stopped, "forge_logs": kept}, indent=1)
    return document


# -- the report ------------------------------------------------------------------------------------------------------


def build_report(document: Mapping[str, Any]) -> dict[str, Any]:
    """Apply the pass rule: every picture complete, no out-of-memory or device loss, every LoRA picture measurably
    different from the control at its own prompt and seed."""

    rows = {row["job_id"]: row for row in document.get("pictures") or []}
    problems: list[str] = []
    table: list[dict[str, Any]] = []
    for picture in plan_mod.all_pictures():
        row = rows.get(picture.job_id)
        if row is None:
            problems.append(f"{picture.job_id}: not run")
            continue
        done = row.get("status") == "completed" and row.get("path")
        if not done:
            problems.append(
                f"{picture.job_id}: {row.get('status')} {row.get('error') or ''}".strip()
            )
        elif row.get("flags"):
            problems.append(f"{picture.job_id}: {'; '.join(row['flags'])}")
        for line in row.get("memory_or_device_errors") or []:
            problems.append(f"{picture.job_id}: {line}")
        difference = None
        if picture.loras and done:
            control = rows.get(picture.control_id) or {}
            difference = mean_difference(row["path"], control.get("path") or "")
            if difference is None:
                problems.append(f"{picture.job_id}: no control picture to compare with")
            elif difference < plan_mod.MIN_MEAN_DIFF:
                problems.append(
                    f"{picture.job_id}: mean difference {difference:g} from its control is under "
                    f"{plan_mod.MIN_MEAN_DIFF:g}"
                )
        peaks = row.get("peaks") or {}
        table.append(
            {
                "job_id": picture.job_id,
                "status": row.get("status"),
                "wall_seconds": row.get("wall_seconds"),
                "vram_peak_mib": peaks.get("vram_peak_mib"),
                "ram_available_min_gb": peaks.get("ram_available_min_gb"),
                "mean_diff_from_control": difference,
                "forge_lora_records": row.get("forge_lora_records") or [],
            }
        )
    return {
        "plan_sha256": document.get("plan_sha256"),
        "passed": not problems,
        "problems": problems,
        "pictures": table,
    }


def report_text(report: Mapping[str, Any]) -> str:
    def cell(value: Any) -> str:
        return "-" if value is None else str(value)

    lines = [
        "# Z9: pinned LoRAs on the full-precision Z-Image Turbo file",
        "",
        f"Plan digest: `{report['plan_sha256']}`",
        f"Verdict: **{'PASS' if report['passed'] else 'FAIL'}** (mechanics only; anatomy is not judged)",
        "",
        "| picture | status | seconds | peak VRAM MiB | lowest free RAM GB | mean diff from control |",
        "|---|---|---|---|---|---|",
    ]
    keys = (
        "job_id",
        "status",
        "wall_seconds",
        "vram_peak_mib",
        "ram_available_min_gb",
        "mean_diff_from_control",
    )
    lines += [
        "| " + " | ".join(cell(row[key]) for key in keys) + " |" for row in report["pictures"]
    ]
    lines += ["", "Forge LoRA log records (an unchanged LoRA set may log nothing):", ""]
    found = [
        f"- {row['job_id']}: {record}"
        for row in report["pictures"]
        for record in row["forge_lora_records"]
    ]
    lines += found or ["- none"]
    if report["problems"]:
        lines += ["", "Problems:", "", *(f"- {problem}" for problem in report["problems"])]
    return "\n".join(lines) + "\n"
