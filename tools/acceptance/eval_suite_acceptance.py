"""Run a video eval suite without the GUI, through the same code as Video Workflow > Evaluate > Queue... (EVAL-HEADLESS).

The suite is loaded and validated exactly as the editor does (``load_eval_suite``, ``validate_draft``).  The job records
come from ``VideoWorkflowController.preview_eval_run`` and are admitted with ``VideoWorkflowController.submit_eval_run``
(one ``JobService.submit_njrs`` call), the two calls behind the panel's Queue... button; the report is
``VideoWorkflowController.build_eval_report``, the call behind Build report.  There is no second compiler, queue, runner
or history: Intent -> Compiler -> NJR -> JobService -> Queue -> ``PipelineRunner.run_njr``.

It reuses the PR-VID-190 acceptance harness unchanged for the isolated scratch workspace and queue (the operator's
settings are read-only), the managed ComfyUI, the resource sampler, preflight and device-loss detection.  Nothing here
stops or kills a process other than a ComfyUI this run's own manager launched.  A live ComfyUI or A1111 this run did
not launch, or a running StableNew app, refuses the run at preflight.

    python -m tools.acceptance.eval_suite_acceptance --suite <suite.json> --dry-run
    python -m tools.acceptance.eval_suite_acceptance --suite <suite.json> [--reports-dir DIR]
    python -m tools.acceptance.eval_suite_acceptance --suite <suite.json> --to-inbox [--source-root DIR ...]
    python -m tools.acceptance.eval_suite_acceptance --suite <suite.json> --read-results BATCH_ID [--jobs-db PATH]

``--to-inbox`` (IDLE-GPU-100 IG-8) writes one ``eval_suite_run`` batch into the running app's batch inbox instead of
driving a stack of its own: no GPU, no backend, no preflight, and it works with the app open.  The file is checked by the
app's own validator before it is written, and the job ids are the app's deterministic ids.  ``--read-results`` reads those
jobs back by id from the repository, read-only.  The inbox setting is the owner's; while it is off the file waits.

``--dry-run`` prints the confirmation the GUI would show and the per-job plan; it uses no GPU, no preflight and no
ComfyUI.  A run stops dispatching on device loss, a resource refusal, two consecutive failed jobs, a job past
``--job-timeout-minutes``, a run past ``--max-minutes`` or (only when asked) ``--vram-ceiling-mib``.  Peak VRAM and the
host-RAM low are otherwise recorded, never a stop (``docs/Subsystems/Testing/TESTING_AND_CI.md`` section 11d), so the
VRAM ceiling is off by default.  Jobs that need a licence confirmation (LTX-2.5) are refused: queue those in the GUI.

Exit codes: 0 all jobs completed, 1 a job failed, 2 device loss, 3 refused at preflight, 4 the suite is invalid or not
queueable, 5 stopped by a rule above.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tools.acceptance import vid190_queue_recycling_acceptance as harness

REPORTS_ROOT = "reports/eval_suite"
EXIT_OK, EXIT_JOB_FAILED, EXIT_DEVICE_LOSS, EXIT_REFUSED, EXIT_SUITE, EXIT_STOPPED = range(6)
CONSECUTIVE_FAILURE_LIMIT = 2
TABLE_COLUMNS = (
    "label",
    "case_id",
    "arm_id",
    "job_id",
    "status",
    "wall_seconds",
    "cold_warm",
    "vram_peak_mib",
    "vram_delta_peak_mib",
    "ram_available_min_gb",
    "temp_peak_c",
    "pcie_width_min",
    "pcie_width_max",
    "pcie_gen_max",
    "note",
)


class SuiteRefused(Exception):
    """The suite cannot be run; ``args[0]`` is the list of problems."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__(problems)
        self.problems = problems


# ------------------------------------------------------------------ the GUI's path


def validate_suite(path: str | Path) -> Any:
    """``load_eval_suite`` plus the editor's ``validate_draft``; returns the loaded suite or raises ``SuiteRefused``."""

    from src.video.video_eval_authoring import EvalSuiteDraft, EvalWorkflowCatalog, validate_draft
    from src.video.video_eval_suite import EvalSuiteError, load_eval_suite

    try:
        suite = load_eval_suite(path)
        validation = validate_draft(EvalSuiteDraft.open(Path(path)), EvalWorkflowCatalog())
    except (EvalSuiteError, OSError, ValueError) as exc:
        raise SuiteRefused([f"{type(exc).__name__}: {exc}"]) from exc
    if validation.errors:
        raise SuiteRefused(list(validation.errors))
    return suite


def make_controller(job_service: Any, output_dir: str | Path) -> Any:
    """The Video Workflow controller on the scratch app facade (the same construction the PR-VID-190 harness uses)."""

    from src.controller.video_workflow_controller import VideoWorkflowController

    app = SimpleNamespace(job_service=job_service, output_dir=str(output_dir))
    return VideoWorkflowController(app_controller=app)


def confirmation_text(plan: Any) -> str:
    """What the panel's Queue... shows before it asks: its preview text, the experimental opt-in line and the question."""

    from src.gui.views.video_eval_panel_v2 import _preview_text

    question = _preview_text(plan)
    if not plan.eligible:
        return "Eval suite not queued.\n" + question
    if plan.experimental_arms:
        question += "\n\nThe suite opts in to experimental workflows for arms: " + ", ".join(
            plan.experimental_arms
        )
    return question + f"\n\nQueue all {len(plan.jobs)} jobs now?"


def licence_confirmations_needed(plan: Any) -> int:
    """How many jobs need the per-job licence confirmation the GUI asks (``0`` when none)."""

    from src.video.licence_attestation import declared_attestation, workflow_ids_of

    return sum(
        1 for job in plan.jobs if declared_attestation(*workflow_ids_of(getattr(job, "njr", None)))
    )


def _helper_summary(workflow: dict[str, Any]) -> str:
    """The frozen helper slots of a compiled job as ``id high/low + id high/low``, or ``none``."""

    slots = workflow.get("helper_loras") or ()
    return " + ".join(f"{s['helper']} {s['high']:g}/{s['low']:g}" for s in slots) or "none"


def _frozen_size(workflow: dict[str, Any]) -> str:
    """The picture size the compiled job froze (``WxH``), or an empty string for an engine that records none."""

    target = (workflow.get("source_preparation") or {}).get("target_dimensions") or {}
    return f"{target['width']}x{target['height']}" if target.get("width") else ""


def job_rows(plan: Any) -> list[dict[str, Any]]:
    """One plain row per compiled job: engine and version, frames, size, seed, helper LoRAs, alignment, driver."""

    rows: list[dict[str, Any]] = []
    for job in plan.jobs:
        workflow = job.njr.config.get("video_workflow") or {}
        engine = job.backend
        if workflow.get("workflow_id"):
            engine = f"{workflow['workflow_id']} {workflow.get('workflow_version', '')}".strip()
        motion = job.motion
        alignment = "n/a" if motion is None else ("on" if motion.alignment is not None else "off")
        rows.append(
            {
                "label": f"{job.case_id}__{job.arm_id}",
                "case_id": job.case_id,
                "arm_id": job.arm_id,
                "job_id": job.job_id,
                "engine": engine,
                "frames": job.frame_count,
                "size": _frozen_size(workflow),
                "helpers": _helper_summary(workflow),
                "seeds": list(job.segment_seeds or (job.seed,)),
                "alignment": alignment,
                "experimental": job.arm_id in plan.experimental_arms,
                "driver": Path(motion.driver_original_path).name if motion is not None else None,
            }
        )
    return rows


def dry_run_text(plan: Any) -> str:
    rows = job_rows(plan)
    lines = [confirmation_text(plan), "", "Per-job plan (no GPU used)"]
    if rows:
        lines.append(
            f"{len(rows)} jobs | engines: {', '.join(dict.fromkeys(r['engine'] for r in rows))} | "
            f"frames: {', '.join(str(f) for f in dict.fromkeys(r['frames'] for r in rows))} | "
            f"seed: {', '.join(str(s) for s in dict.fromkeys(s for r in rows for s in r['seeds']))} | "
            f"alignment: {', '.join(dict.fromkeys(r['alignment'] for r in rows))}"
        )
    for number, row in enumerate(rows, start=1):
        lines.append(
            f"{number:2d}. {row['case_id']} x {row['arm_id']} | {row['engine']} | {row['frames']} frames | "
            f"seed {','.join(map(str, row['seeds']))} | alignment {row['alignment']}"
            + (f" | {row['size']}" if row["size"] else "")
            + (f" | helpers {row['helpers']}" if row["helpers"] != "none" else "")
            + (" | experimental opt-in" if row["experimental"] else "")
            + (f" | driver {row['driver']}" if row["driver"] else "")
            + f" | {row['job_id']}"
        )
    return "\n".join(lines)


# ------------------------------------------------------------------ preflight refusals


def refusals(state: dict[str, Any], gui_running: bool) -> list[str]:
    """Why this run must not start (empty when it may)."""

    reasons: list[str] = []
    if gui_running:
        reasons.append(
            "the StableNew app is running; close it first (it shares the GPU and the settings)."
        )
    if state.get("comfy_endpoint_state") != "free":
        reasons.append(
            "a ComfyUI is serving the configured endpoint; it is never adopted or stopped, close it yourself first."
        )
    if state.get("a1111_endpoint_state") not in {"free", "unconfigured"}:
        reasons.append(
            "A1111/Forge is serving its configured endpoint; it is never adopted or stopped, close it yourself first."
        )
    return reasons


def gui_is_running() -> bool:
    from src.utils.single_instance import SingleInstanceLock

    return SingleInstanceLock.is_gui_running()


# ------------------------------------------------------------------ telemetry


def _pcie_query() -> tuple[int, int]:
    out = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=pcie.link.width.current,pcie.link.gen.current",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=10,
    )
    width, gen = (int(part) for part in out.strip().splitlines()[0].split(","))
    return width, gen


class PcieWatch:
    """Polls the PCIe link while a job runs (the harness sampler has no link fields); owned thread, always joined."""

    def __init__(
        self, query: Callable[[], tuple[int, int]] | None = None, interval: float = 2.0
    ) -> None:
        self._query = query or _pcie_query  # resolved per run, so a test can replace it
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.samples = 0
        self.errors = 0
        self.width_min: int | None = None
        self.width_max: int | None = None
        self.gen_max: int | None = None

    def _sample(self) -> None:
        try:
            width, gen = self._query()
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            self.errors += 1
            return
        self.samples += 1
        self.width_min = width if self.width_min is None else min(self.width_min, width)
        self.width_max = width if self.width_max is None else max(self.width_max, width)
        self.gen_max = gen if self.gen_max is None else max(self.gen_max, gen)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self._sample()

    def __enter__(self) -> PcieWatch:
        self._sample()
        self._thread = threading.Thread(target=self._run, name="eval-pcie-watch", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._sample()

    def as_dict(self) -> dict[str, Any]:
        return {
            "samples": self.samples,
            "errors": self.errors,
            "width_min": self.width_min,
            "width_max": self.width_max,
            "gen_max": self.gen_max,
        }


def telemetry_row(meta: dict[str, Any], record: dict[str, Any] | None) -> dict[str, Any]:
    """One table row; a job that was never dispatched says so in ``note``."""

    row: dict[str, Any] = dict.fromkeys(TABLE_COLUMNS, "")
    row.update({key: meta.get(key, "") for key in ("label", "case_id", "arm_id", "job_id")})
    if record is None:
        row.update(status="not_dispatched", note="stopped before this job was dispatched")
        return row
    peaks = record.get("peaks") or {}
    pcie = record.get("pcie") or {}
    before = record.get("before") or {}
    running = before.get("running")
    row.update(
        status=record.get("status", ""),
        wall_seconds=record.get("wall_seconds", ""),
        cold_warm="unknown" if running is None else ("warm" if running else "cold"),
        vram_peak_mib=peaks.get("vram_peak_mib", ""),
        vram_delta_peak_mib=peaks.get("vram_delta_peak_mib", ""),
        ram_available_min_gb=peaks.get("ram_available_min_gb", ""),
        temp_peak_c=peaks.get("temp_peak_c", ""),
        pcie_width_min=pcie.get("width_min", ""),
        pcie_width_max=pcie.get("width_max", ""),
        pcie_gen_max=pcie.get("gen_max", ""),
        note=str(record.get("error") or "")[:160],
    )
    return row


def format_table(rows: list[dict[str, Any]]) -> str:
    cells = [list(TABLE_COLUMNS)] + [
        [str(row.get(key, "")) for key in TABLE_COLUMNS] for row in rows
    ]
    widths = [max(len(line[i]) for line in cells) for i in range(len(TABLE_COLUMNS))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(line, widths, strict=True)).rstrip()
        for line in cells
    )


def write_telemetry(rows: list[dict[str, Any]], reports_dir: Path) -> tuple[Path, Path]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    csv_path = reports_dir / "telemetry_table.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(TABLE_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)
    text_path = reports_dir / "telemetry_table.txt"
    text_path.write_text(format_table(rows) + "\n", encoding="utf-8")
    return csv_path, text_path


# ------------------------------------------------------------------ stop rules


@dataclass
class StopRules:
    """Evaluated after every job; ``check`` returns ``(reason, exit_code)`` to stop dispatching, else ``None``."""

    job_timeout_seconds: float | None = None
    vram_ceiling_mib: float | None = None
    consecutive_failures: int = 0
    #: Stop after this many failed jobs in a row; ``0`` never stops on failures alone (device loss and resource refusals
    #: still do), for a screen whose rule is "a failed job is recorded and the next one runs" (CONT-3).
    consecutive_limit: int = CONSECUTIVE_FAILURE_LIMIT

    def check(self, record: dict[str, Any]) -> tuple[str, int] | None:
        label = record.get("label")
        if harness._device_loss(record):
            return f"GPU device-loss signal after {label}; no further dispatch", EXIT_DEVICE_LOSS
        if harness._clean_resource_failure(record):
            return f"resource refusal on {label}; no further dispatch", EXIT_STOPPED
        if record.get("status") == "completed":
            self.consecutive_failures = 0
        else:
            self.consecutive_failures += 1
            if self.consecutive_limit and self.consecutive_failures >= self.consecutive_limit:
                return (
                    f"{self.consecutive_failures} consecutive failed jobs (last {label}); no further dispatch",
                    EXIT_STOPPED,
                )
        wall = record.get("wall_seconds")
        if (
            self.job_timeout_seconds
            and isinstance(wall, int | float)
            and wall > self.job_timeout_seconds
        ):
            return (
                f"{label} ran {wall}s, past the {self.job_timeout_seconds:.0f}s job timeout",
                EXIT_STOPPED,
            )
        peak = (record.get("peaks") or {}).get("vram_peak_mib")
        if self.vram_ceiling_mib and isinstance(peak, int | float) and peak > self.vram_ceiling_mib:
            return (
                f"{label} peaked at {peak} MiB VRAM, past the {self.vram_ceiling_mib:.0f} MiB ceiling",
                EXIT_STOPPED,
            )
        return None


# ------------------------------------------------------------------ the run


def run(
    args: argparse.Namespace, state: dict[str, Any], *, clock: Callable[[], float] = time.monotonic
) -> int:
    reports_dir = Path(args.reports_dir)
    workspace = reports_dir / "workspace"
    evidence: dict[str, Any] = {"suite": str(args.suite), "preflight": state, "jobs": []}
    stack = harness._Stack()
    code = EXIT_JOB_FAILED
    rows: list[dict[str, Any]] = []
    try:
        harness._build_stack(stack, workspace)
        controller = make_controller(stack.service, workspace / "output")
        plan = controller.preview_eval_run(args.suite)
        evidence["confirmation"] = confirmation_text(plan)
        evidence["plan"] = job_rows(plan)
        if not plan.eligible:
            evidence["refused"] = "the suite is not queueable"
            print(evidence["confirmation"])
            code = EXIT_SUITE
        elif needing := licence_confirmations_needed(plan):
            evidence["refused"] = f"{needing} job(s) need the per-job licence confirmation"
            print(
                f"STOP: {evidence['refused']}; queue this suite from the GUI, where the owner confirms it."
            )
            code = EXIT_SUITE
        else:
            code = _dispatch(controller, stack, plan, args, evidence, rows, clock)
        evidence["final_gpu"] = harness._driver_gpu()
    except BaseException as exc:
        evidence["aborted"] = f"{type(exc).__name__}: {exc}"[:500]
        raise
    finally:
        owned, errors = harness._teardown(stack)
        evidence["teardown_stopped_owned_comfy"] = owned
        evidence["teardown_errors"] = errors
        if rows:
            evidence["telemetry_table"] = [str(path) for path in write_telemetry(rows, reports_dir)]
        harness._write_evidence(evidence)
    if rows:
        print(format_table(rows))
    print(f"evidence: {reports_dir / 'acceptance.json'}")
    return code or (EXIT_JOB_FAILED if errors else EXIT_OK)


def _dispatch(
    controller: Any,
    stack: Any,
    plan: Any,
    args: argparse.Namespace,
    evidence: dict[str, Any],
    rows: list[dict[str, Any]],
    clock: Callable[[], float],
) -> int:
    admission = controller.submit_eval_run(plan)  # ONE JobService.submit_njrs call
    evidence["admission"] = {
        "run_id": admission.run_id,
        "run_dir": str(admission.run_dir),
        "job_ids": list(admission.job_ids),
    }
    metas = job_rows(plan)
    by_id = {meta["job_id"]: meta for meta in metas}
    rules = StopRules(
        job_timeout_seconds=(args.job_timeout_minutes * 60) if args.job_timeout_minutes else None,
        vram_ceiling_mib=args.vram_ceiling_mib,
        consecutive_limit=getattr(args, "consecutive_failure_limit", CONSECUTIVE_FAILURE_LIMIT),
    )
    comfy_url = evidence["preflight"].get("comfy_base_url")
    deadline = clock() + args.max_minutes * 60 if args.max_minutes else None
    stop: tuple[str, int] | None = None
    records: dict[str, dict[str, Any]] = {}
    for job_id in admission.job_ids:
        meta = by_id[job_id]
        if stop is None and deadline is not None and clock() > deadline:
            stop = (
                f"the {args.max_minutes:g}-minute run limit passed; no further dispatch",
                EXIT_STOPPED,
            )
        if stop is not None:
            continue
        with PcieWatch() as pcie:
            record = harness._run_one(stack, job_id, meta["label"], meta["frames"], comfy_url)
        record["pcie"] = pcie.as_dict()
        record["case_id"], record["arm_id"] = meta["case_id"], meta["arm_id"]
        records[job_id] = record
        evidence["jobs"].append(record)
        harness._write_evidence(evidence)
        stop = rules.check(record)
    rows.extend(telemetry_row(by_id[job_id], records.get(job_id)) for job_id in admission.job_ids)
    if stop is not None:
        evidence["hard_stop"] = stop[0]
    try:
        report = controller.build_eval_report(admission.run_dir)  # the same call as Build report
        evidence["report"] = {"path": str(report.report_path), "summary": report.summary()}
    except Exception as exc:  # noqa: BLE001 - the report is evidence, never the verdict
        evidence["report_error"] = f"{type(exc).__name__}: {exc}"[:500]
    if stop is not None:
        return stop[1]
    done = [records[job_id].get("status") == "completed" for job_id in admission.job_ids]
    return EXIT_OK if done and all(done) else EXIT_JOB_FAILED


# ------------------------------------------------------------------ command line


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--suite", default="", help="path of the eval suite JSON")
    parser.add_argument(
        "--to-inbox",
        action="store_true",
        help="write a batch for the running app's idle-GPU inbox instead of running (IG-8)",
    )
    parser.add_argument(
        "--batch-id", default="", help="inbox batch id (default from the suite id and time)"
    )
    parser.add_argument("--inbox-root", default="", help="inbox folder (default: the app's)")
    parser.add_argument(
        "--source-root",
        action="append",
        default=[],
        help="allowed root for the pre-write path check (repeatable; default the suite's folder). "
        "The app's own configured roots decide at pickup",
    )
    parser.add_argument(
        "--read-results", default="", metavar="BATCH_ID", help="print the batch's jobs by id"
    )
    parser.add_argument(
        "--jobs-db",
        default="",
        help="repository for --read-results (default state/jobs.sqlite3)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the confirmation and plan; no GPU, no preflight",
    )
    parser.add_argument(
        "--reports-dir", default="", help=f"evidence folder (default {REPORTS_ROOT}/<suite>_<time>)"
    )
    parser.add_argument(
        "--max-minutes", type=float, default=0.0, help="stop dispatching after this many minutes"
    )
    parser.add_argument(
        "--job-timeout-minutes",
        type=float,
        default=0.0,
        help="stop when a job ran longer than this",
    )
    parser.add_argument(
        "--consecutive-failure-limit",
        type=int,
        default=CONSECUTIVE_FAILURE_LIMIT,
        help="stop after this many failed jobs in a row (default %(default)s; 0 never stops on failures alone)",
    )
    parser.add_argument(
        "--vram-ceiling-mib",
        type=float,
        default=None,
        help="stop when a job's peak VRAM passes this (off by default: usage is recorded, not a stop, section 11d)",
    )
    return parser


def _batch_id(args: argparse.Namespace, suite: Any) -> str:
    if args.batch_id:
        return str(args.batch_id)
    stem = re.sub(r"[^a-z0-9]+", "-", f"eval-{suite.suite_id}".lower()).strip("-")[:50]
    return f"{stem}-{datetime.now():%Y%m%d-%H%M%S}"


def _job_count(suite_path: str) -> tuple[int, Any]:
    with tempfile.TemporaryDirectory() as scratch:
        output = Path(scratch) / "output"
        output.mkdir()
        plan = make_controller(None, output).preview_eval_run(suite_path)
    return len(plan.jobs), plan


def to_inbox(args: argparse.Namespace, suite: Any) -> int:
    """Write the suite as one ``eval_suite_run`` batch. Plans only (no GPU); refuses what the app would refuse."""

    from tools.acceptance import inbox_batch

    count, plan = _job_count(args.suite)
    if not plan.eligible:
        print("STOP: the suite is not queueable:\n" + dry_run_text(plan))
        return EXIT_SUITE
    if needing := licence_confirmations_needed(plan):
        print(
            f"STOP: {needing} job(s) need the per-job licence confirmation; queue this suite from the GUI."
        )
        return EXIT_SUITE
    suite_path = Path(args.suite).resolve()
    batch = inbox_batch.build_batch(
        batch_id=_batch_id(args, suite),
        label=f"Eval suite {suite.suite_id}"[:120],
        reason=f"idle-GPU eval suite run of {count} job(s)",
        created_by="tools.acceptance.eval_suite_acceptance",
        intents=[
            {
                "kind": "eval_suite_run",
                "suite": str(suite_path),
                "suite_digest": "sha256:" + str(suite.sha256).removeprefix("sha256:"),
            }
        ],
    )
    try:
        target, checked = inbox_batch.write_batch(
            batch,
            source_roots=args.source_root or [str(suite_path.parent)],
            inbox_root=args.inbox_root or None,
        )
    except (ValueError, OSError) as exc:
        print(f"STOP: the batch was not written: {exc}")
        return EXIT_SUITE
    print(f"batch {checked.batch_id} written: {target}")
    print(f"{count} job(s); read them back with --suite ... --read-results {checked.batch_id}")
    return EXIT_OK


def read_back(args: argparse.Namespace) -> int:
    """Read the batch's jobs by their deterministic ids from the repository, read-only."""

    from src.app.batch_inbox.validator import parse_batch_bytes
    from tools.acceptance import inbox_batch

    path = inbox_batch.find_batch(args.read_results, inbox_root=args.inbox_root or None)
    if path is None:
        print(f"STOP: batch {args.read_results} is not in the inbox")
        return EXIT_SUITE
    suite_path = Path(args.suite).resolve()
    batch = parse_batch_bytes(
        path.read_bytes(), source_roots=args.source_root or [str(suite_path.parent)]
    )
    count, _plan = _job_count(args.suite)
    rows = inbox_batch.read_results(
        args.jobs_db or "state/jobs.sqlite3", inbox_batch.job_ids_for(batch, [count])
    )
    summary = {"batch_id": batch.batch_id, "counts": inbox_batch.summarize(rows), "jobs": rows}
    print(json.dumps(summary, indent=2))
    return EXIT_OK if rows and all(r["status"] == "completed" for r in rows) else EXIT_JOB_FAILED


def main(argv: list[str] | None = None) -> int:
    for stream in (
        sys.stdout,
        sys.stderr,
    ):  # the plan text holds non-ASCII separators; a cp1252 console must not fail
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if not args.suite:
        print("STOP: --suite is required")
        return EXIT_SUITE
    try:
        suite = validate_suite(args.suite)
    except SuiteRefused as exc:
        print("STOP: the suite did not validate:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_SUITE
    if args.read_results:
        return read_back(args)
    if args.to_inbox:
        return to_inbox(args, suite)
    if not args.reports_dir:
        args.reports_dir = f"{REPORTS_ROOT}/{suite.suite_id}_{datetime.now():%Y%m%d_%H%M%S}"
    harness.REPORTS = Path(args.reports_dir)
    if args.dry_run:
        output = Path(args.reports_dir) / "workspace" / "output"
        output.mkdir(parents=True, exist_ok=True)
        plan = make_controller(None, output).preview_eval_run(args.suite)
        print(dry_run_text(plan))
        return EXIT_OK if plan.eligible else EXIT_SUITE
    state = harness.preflight()
    print(json.dumps(state, indent=2))
    problems = refusals(state, gui_is_running())
    if problems:
        print("STOP:\n" + "\n".join(f"  - {problem}" for problem in problems))
        return EXIT_REFUSED
    return run(args, state)


if __name__ == "__main__":
    sys.exit(main())
