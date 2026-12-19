"""LIMITS-AUDIT item 5 re-baseline commands (``docs/assessments/2026-11-30_LIMITS-AUDIT_self_imposed_limits.md`` section 6, item 5).

    python -m tools.qualification.limits_item5 --dry-run [--bindings FILE] [--arms A,B] [--workdir DIR]
    python -m tools.qualification.limits_item5 --emit-batch --plan-digest D --bindings FILE [--arms A,B] [--workdir DIR] [--inbox-root DIR] [--batch-id ID]
    python -m tools.qualification.limits_item5 --run-direct --plan-digest D --bindings FILE [--arms A,B] [--workdir DIR] [--attest-ltx-licence]
    python -m tools.qualification.limits_item5 --report --bindings FILE --jobs-db FILE [--workdir DIR] [--baseline-vram-mib N --baseline-ram-mib N] [--nvlddmkm-events N]

``--dry-run`` prints the plan, its digest, the arms (which go through the inbox and which are direct and why), the limit
records it re-baselines and whether the register still shows the recorded figures, and, when the bindings are complete, checks the
batch with the app's own validator. It writes nothing, starts nothing and contacts nothing.

``--emit-batch`` writes one ``stablenew.batch-inbox.v1`` batch for the inbox arms into ``incoming\\`` (atomically) and records
which job id is which run in ``emitted.json``; the app runs it when the GPU is idle. ``--run-direct`` is the guarded runner for
the arms the inbox cannot carry: it launches its own ComfyUI and runs on the GPU, so it follows the GPU rule in AGENTS.md section 5. ``--report`` reads the jobs back by exact id (read-only) and
writes ``report.json`` and ``report.md``: peaks, pass or fail against the recorded limit and the value that would be proposed.
No limit, catalog version or setting is changed by any of them.

Exit codes: 0 ok, 1 refused (digest, bindings, batch rejected, file exists), 2 the run stopped, 3 refused at the guards,
5 finished but a limit did not pass or an arm was skipped.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from src.app.batch_inbox.reasons import BatchRejected
from src.app.batch_inbox.store import default_inbox_root
from src.utils.atomic_io import atomic_write_json, atomic_write_text
from tools.diagnostics import limit_records
from tools.qualification.char_lib_cls1.run import RunRefused
from tools.qualification.limits_item5 import direct as direct_mod
from tools.qualification.limits_item5 import inbox as inbox_mod
from tools.qualification.limits_item5 import live as live_mod
from tools.qualification.limits_item5 import plan as plan_mod
from tools.qualification.limits_item5 import report as report_mod
from tools.qualification.limits_item5 import results as results_mod

DEFAULT_WORKDIR = Path.home() / "qual" / "limits-item5" / "run"
DECLARED_HOST = Path(__file__).resolve().parents[3] / "config" / "declared_host.json"
EMITTED_FILE = "emitted.json"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_GUARD, EXIT_INCOMPLETE = 0, 1, 2, 3, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.limits_item5", description=__doc__
    )
    mode = p.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "emit-batch", "run-direct", "report"):
        mode.add_argument(f"--{flag}", action="store_true")
    p.add_argument("--plan", default=str(plan_mod.PLAN_FILE))
    p.add_argument("--plan-digest", default="")
    p.add_argument(
        "--bindings", default="", help="JSON file: the Custom-profile recipes and the still picture"
    )
    p.add_argument("--arms", default="")
    p.add_argument("--workdir", default=str(DEFAULT_WORKDIR))
    p.add_argument(
        "--inbox-root", default="", help="default: %%LOCALAPPDATA%%\\StableNew\\batch-inbox"
    )
    p.add_argument("--batch-id", default="")
    p.add_argument(
        "--jobs-db", default="", help="the job repository file (state\\jobs.sqlite3), read-only"
    )
    p.add_argument("--baseline-vram-mib", type=float)
    p.add_argument("--baseline-ram-mib", type=float)
    p.add_argument("--nvlddmkm-events", type=int)
    p.add_argument("--attest-ltx-licence", action="store_true")
    return p


def _bindings(args: argparse.Namespace) -> dict[str, Any]:
    return json.loads(Path(args.bindings).read_text(encoding="utf-8")) if args.bindings else {}


def _arms(args: argparse.Namespace, plan: dict[str, Any]) -> list[str]:
    wanted = [a.strip() for a in args.arms.split(",") if a.strip()]
    unknown = [a for a in wanted if a not in plan["arms"]]
    if unknown:
        raise ValueError(
            f"unknown arm(s) {', '.join(unknown)}; the plan has {', '.join(plan['arm_order'])}"
        )
    return wanted


def _out(text: str = "") -> None:
    print(text)


def _dry_run(args: argparse.Namespace, plan: dict[str, Any], digest: str, arms: list[str]) -> int:
    _out(f"plan digest {digest}")
    _out(f"host {report_mod.host_from_declared(DECLARED_HOST)}")
    for line in plan_mod.describe(plan, arms or None):
        _out(f"  {line}")
    for arm in plan_mod.arms_of(plan, plan_mod.ROUTE_DIRECT):
        if not arms or arm in arms:
            _out(f"  {arm} is direct: {plan['arms'][arm]['why_direct']}")
    records, _ = limit_records.load_all()
    problems = plan_mod.check_register(plan, records)
    for limit in plan["limits"]:
        _out(
            f"  limit {limit['id']:<14} {limit['record']}  recorded {json.dumps(limit['recorded'])}"
        )
    for problem in problems:
        _out(f"REGISTER DRIFT: {problem}")
    build = inbox_mod.build_batch(plan, "dry-run", arms or None)
    for arm, why in build.skipped.items():
        _out(f"  not written: {arm}: {why}")
    if build.batch["intents"]:
        try:
            checked = inbox_mod.validate(build.batch)
            _out(f"batch checks out: {len(build.refs)} intents, digest {checked.digest}")
        except BatchRejected as exc:
            _out(f"batch REJECTED by the validator: {exc.reason} {exc.detail}")
            return EXIT_REFUSED
    return EXIT_REFUSED if problems else EXIT_OK


def _emit(args: argparse.Namespace, plan: dict[str, Any], digest: str, arms: list[str]) -> int:
    if args.plan_digest != digest:
        _out(f"refused: --plan-digest {args.plan_digest!r} is not this plan's digest {digest}")
        return EXIT_REFUSED
    batch_id = args.batch_id or f"limits-item5-{digest[:12]}"
    build = inbox_mod.build_batch(plan, batch_id, arms or None)
    incoming = (Path(args.inbox_root) if args.inbox_root else default_inbox_root()) / "incoming"
    try:
        checked = inbox_mod.write_batch(build, incoming)
    except (BatchRejected, ValueError, FileExistsError) as exc:
        _out(f"refused: {exc}")
        return EXIT_REFUSED
    workdir = Path(args.workdir)
    jobs = {job_id: asdict(ref) for job_id, ref in inbox_mod.job_ids(build, checked).items()}
    atomic_write_json(
        workdir / EMITTED_FILE,
        {
            "batch_id": batch_id,
            "plan_digest": digest,
            "batch_digest": checked.digest,
            "jobs": jobs,
            "skipped": build.skipped,
        },
        indent=2,
    )
    _out(
        f"wrote {incoming / (batch_id + '.batch.json')}: {len(jobs)} jobs; ids in {workdir / EMITTED_FILE}"
    )
    for arm, why in build.skipped.items():
        _out(f"  not written: {arm}: {why}")
    return EXIT_INCOMPLETE if build.skipped else EXIT_OK


def _run_direct(args: argparse.Namespace, plan: dict[str, Any], arms: list[str]) -> int:
    try:
        outcome = direct_mod.run_direct(
            plan,
            expected_digest=args.plan_digest,
            workdir=Path(args.workdir),
            executor=live_mod.LiveExecutor(
                plan, workdir=Path(args.workdir), attested=args.attest_ltx_licence
            ),
            arms=arms,
            attested=args.attest_ltx_licence,
        )
    except RunRefused as exc:
        _out(f"refused: {exc}")
        return EXIT_GUARD if "listens" in str(exc) or "running" in str(exc) else EXIT_REFUSED
    for arm, why in outcome.skipped.items():
        _out(f"  skipped {arm}: {why}")
    if outcome.stopped:
        _out(f"stopped: {outcome.stopped}")
        return EXIT_STOPPED
    return EXIT_OK if outcome.complete else EXIT_INCOMPLETE


def _report(args: argparse.Namespace, plan: dict[str, Any], digest: str) -> int:
    workdir = Path(args.workdir)
    observations: list[results_mod.Observation] = []
    emitted_path = workdir / EMITTED_FILE
    if emitted_path.exists():
        emitted = json.loads(emitted_path.read_text(encoding="utf-8"))
        if emitted.get("plan_digest") != digest:
            _out("refused: the batch in this workdir was written for a different plan or bindings")
            return EXIT_REFUSED
        if not args.jobs_db:
            _out("refused: --jobs-db is needed to read the inbox jobs back")
            return EXIT_REFUSED
        observations += results_mod.collect(
            emitted, results_mod.SqliteJobSource(Path(args.jobs_db))
        )
    direct_path = workdir / direct_mod.RESULTS_FILE
    if direct_path.exists():
        observations += results_mod.direct_observations(
            json.loads(direct_path.read_text(encoding="utf-8"))
        )
    host = report_mod.host_from_declared(
        DECLARED_HOST,
        baseline_vram_mib=args.baseline_vram_mib,
        baseline_ram_mib=args.baseline_ram_mib,
        device_events=args.nvlddmkm_events,
    )
    report = report_mod.build_report(plan, digest, observations, host)
    atomic_write_json(workdir / "report.json", report, indent=2)
    markdown = report_mod.render_markdown(report)
    atomic_write_text(workdir / "report.md", markdown)
    _out(markdown)
    return EXIT_OK if all(item["pass"] for item in report["limits"]) else EXIT_INCOMPLETE


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        plan = plan_mod.load_plan(Path(args.plan), _bindings(args))
        arms = _arms(args, plan)
    except (ValueError, OSError) as exc:
        _out(f"refused: {exc}")
        return EXIT_REFUSED
    digest = plan_mod.plan_digest(plan)
    if args.dry_run:
        return _dry_run(args, plan, digest, arms)
    if args.emit_batch:
        return _emit(args, plan, digest, arms)
    if args.run_direct:
        return _run_direct(args, plan, arms)
    return _report(args, plan, digest)


if __name__ == "__main__":
    sys.exit(main())
