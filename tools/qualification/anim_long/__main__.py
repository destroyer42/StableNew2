"""ANIM-LONG test commands (work package ``docs/work_packages/ANIM-LONG_follow_whole_driver.md``).

    python -m tools.qualification.anim_long --dry-run [--groups cache ref pose blend rerun] [--cases ID ...] [--check-files] [--compile]
    python -m tools.qualification.anim_long --run --plan-digest D [--groups ...] [--cases ...] [--workdir DIR]
    python -m tools.qualification.anim_long --build-sittings --workdir DIR [--sitting NAME ...] [--register]
    python -m tools.qualification.anim_long --report --workdir DIR
    python -m tools.qualification.anim_long --recover-joined --workdir RUN_DIR --output-root DIR --out NEW_DIR --expect CASE=FRAMES ...

``--dry-run`` prints the planned jobs, the plan digest and the estimated GPU time.  It reads the config
(``C:/Users/rob/qual/animlong/config.json`` unless ``--config``), starts nothing and queues nothing.  ``--check-files`` also
re-hashes each picture and driver against the config.  ``--compile`` also builds every job's NJR (FFmpeg prepares the
driver windows; a capturing job service keeps the NJRs, so nothing is queued or run).  ``--run`` refuses unless
``--plan-digest`` is the digest of the plan it would run and the work folder is empty, then queues and runs the jobs
one at a time through the canonical path; the StableNew app must be closed and no other ComfyUI or Forge may be serving.
``--build-sittings`` makes the blind phone sittings of a finished run on demand; ``--report`` prints the cache
comparison (wall time, peak host RAM used, whether the outputs match).

Exit codes: 0 ok, 1 refused (config, files, digest, work folder, selection), 2 GPU device-loss signal, 3 refused at
preflight, 4 a job failed or was refused, 5 stopped by a runner rule.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from tools.qualification.anim_long import joined as joined_mod
from tools.qualification.anim_long import plan as plan_mod
from tools.qualification.anim_long import run as run_mod
from tools.qualification.anim_long import sittings

EXIT_REFUSED = run_mod.EXIT_REFUSED


def _cases_and_jobs(args: argparse.Namespace) -> tuple[Any, Any] | None:
    try:
        cases = plan_mod.load_config(Path(args.config))
        if args.cases:
            unknown = [c for c in args.cases if c not in {case.case_id for case in cases}]
            if unknown:
                raise plan_mod.PlanRefused([f"unknown case(s) {', '.join(unknown)}"])
            cases = tuple(case for case in cases if case.case_id in args.cases)
        jobs = plan_mod.jobs_of(cases, args.groups)
    except plan_mod.PlanRefused as error:
        print("STOP: the plan cannot be made:\n" + "\n".join(f"  - {p}" for p in error.problems))
        return None
    return cases, jobs


def describe(cases: Any, jobs: Any, groups: Any) -> list[str]:
    low, high = plan_mod.estimate_minutes(jobs)
    chosen = plan_mod.groups_of(groups)
    return [
        f"ANIM-LONG plan: groups {', '.join(chosen)}; {len(cases)} case(s); {len(jobs)} job(s)",
        *(f"  {plan_mod.describe(job)}" for job in jobs),
        f"plan digest:        {plan_mod.plan_digest(cases, groups)}",
        f"estimated GPU time: {low} to {high} min (about {low / 60:.1f} to {high / 60:.1f} h; app closed)",
    ]


def dry_run(args: argparse.Namespace) -> int:
    made = _cases_and_jobs(args)
    if made is None:
        return EXIT_REFUSED
    cases, jobs = made
    print("\n".join(describe(cases, jobs, args.groups)))
    status = 0
    if args.plan_digest:
        same = args.plan_digest == plan_mod.plan_digest(cases, args.groups)
        print(f"--plan-digest {'matches' if same else 'DOES NOT MATCH'} this plan")
    if args.check_files or args.compile:
        problems = plan_mod.check_files(cases)
        if problems:
            print("files:\n" + "\n".join(f"  - {p}" for p in problems))
            return EXIT_REFUSED
        print("files: every picture and driver is present and matches the config's SHA-256")
    if args.compile:
        work = Path(args.workdir or plan_mod.DEFAULT_WORKDIR.with_name("dry"))
        print(f"\ncompiling {len(jobs)} job(s) offline into {work} (no queue, no GPU, no ComfyUI)")
        for row in run_mod.compile_jobs(jobs, work):
            print("  " + json.dumps(row, sort_keys=True, default=str))
            status = status or (EXIT_REFUSED if "refused" in row else 0)
    return status


def run_plan(args: argparse.Namespace, session_factory: Any = None) -> int:
    made = _cases_and_jobs(args)
    if made is None:
        return EXIT_REFUSED
    cases, jobs = made
    digest = plan_mod.plan_digest(cases, args.groups)
    print("\n".join(describe(cases, jobs, args.groups)))
    if args.plan_digest != digest:
        print(
            f"STOP: --plan-digest {args.plan_digest!r} is not the digest of this plan; nothing was run."
        )
        return EXIT_REFUSED
    problems = plan_mod.check_files(cases)
    if problems:
        print(
            "STOP: the files are not as the config names them:\n"
            + "\n".join(f"  - {p}" for p in problems)
        )
        return EXIT_REFUSED
    work = Path(args.workdir or plan_mod.DEFAULT_WORKDIR)
    if work.exists() and any(work.iterdir()):
        print(f"STOP: {work} is not empty; a run is never started over another's evidence.")
        return EXIT_REFUSED
    work.mkdir(parents=True, exist_ok=True)
    (work / "plan.json").write_text(
        json.dumps(
            {
                "plan_digest": digest,
                "jobs": [job.key for job in jobs],
                **plan_mod.plan_record(cases, args.groups),
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    from tools.acceptance import eval_suite_acceptance as headless
    from tools.acceptance import vid190_queue_recycling_acceptance as harness

    state = harness.preflight()
    print(json.dumps(state, indent=2))
    refused = headless.refusals(state, headless.gui_is_running())
    if refused:
        print("STOP:\n" + "\n".join(f"  - {reason}" for reason in refused))
        return run_mod.EXIT_PREFLIGHT
    import psutil

    total = round(psutil.virtual_memory().total / 1e9, 2)
    session = (session_factory or run_mod.RunSession)(work, state)
    try:
        code, record = run_mod.run_jobs(jobs, session, work, digest=digest, total_ram_gb=total)
    finally:
        closer = getattr(session, "close", None)
        if closer is not None:
            owned, errors = closer()
            if errors:
                print("teardown: " + "; ".join(errors))
    for entry in record["jobs"].values():
        print(
            f"  {entry['job']:<32} {entry.get('status'):<10} {entry.get('wall_seconds')} s  "
            f"peak RAM used {entry.get('peak_ram_used_gb')} GB"
        )
    if record.get("stopped"):
        print(f"STOPPED: {record['stopped']}")
    print(
        f"\nrun record: {work / run_mod.RECORD}\nnext: --report --workdir {work}; --build-sittings --workdir {work}"
    )
    return code


def build_sittings(args: argparse.Namespace) -> int:
    made = _cases_and_jobs(args)
    if made is None:
        return EXIT_REFUSED
    cases, _jobs = made
    work = Path(args.workdir)
    try:
        record = sittings.load_run(work)
        names = args.sitting or list(sittings.NAMES)
        built = []
        for name in names:
            try:
                built.append(
                    (name, sittings.build(name, record, {c.case_id: c for c in cases}, work))
                )
            except sittings.SittingRefused as error:
                if args.sitting:
                    raise
                print(f"skipped {name}: {error}")
    except (sittings.SittingRefused, FileExistsError, ValueError, KeyError) as error:
        print(f"STOP: {type(error).__name__}: {error}")
        return EXIT_REFUSED
    folder = None
    for _name, item in built:
        print(f"built {item['task_id']}: {item['spec']}")
        if args.register:
            folder = folder or _rating_folder(args)
            print("  registered:", sittings.register(Path(item["spec"]), folder))
        else:
            print(f"  register with: python -m tools.review_gateway_rating register {item['spec']}")
    return 0


def recover_joined(args: argparse.Namespace) -> int:
    """Verify the joined movies of a finished run and build the blind ``blend-joined`` sitting in a new folder.

    Writes only under ``--out`` (refused when it exists); registers and sends nothing."""

    made = _cases_and_jobs(args)
    if made is None:
        return EXIT_REFUSED
    cases, _jobs = made
    out = Path(args.out)
    try:
        expected = {}
        for item in args.expect:
            case_id, _, frames = item.partition("=")
            expected[case_id] = int(frames)
        if not expected or not args.output_root or not args.out:
            raise sittings.SittingRefused(
                "--recover-joined needs --expect, --output-root and --out"
            )
        if out.exists():
            raise sittings.SittingRefused(f"{out} exists; recoveries never overwrite")
        recovered = joined_mod.recover(
            sittings.load_run(Path(args.workdir)), Path(args.output_root), expected
        )
        out.mkdir(parents=True)
        (out / run_mod.RECORD).write_text(json.dumps(recovered, indent=1, sort_keys=True), "utf-8")
        built = sittings.build(
            "blend-joined", recovered, {c.case_id: c for c in cases if c.case_id in expected}, out
        )
    except (joined_mod.JoinedRefused, sittings.SittingRefused, ValueError, OSError) as error:
        print(f"STOP: {type(error).__name__}: {error}")
        return EXIT_REFUSED
    print(f"join changes per case (frames differing near each join): {recovered['join_changes']}")
    print(f"built {built['task_id']}: {built['spec']}")
    return 0


def _rating_folder(args: argparse.Namespace) -> Path:
    if args.rating_folder:
        return Path(args.rating_folder)
    from src.app.review_gateway_ratings import default_rating_folder

    return Path(default_rating_folder())


def report(args: argparse.Namespace) -> int:
    try:
        record = sittings.load_run(Path(args.workdir))
    except sittings.SittingRefused as error:
        print(f"STOP: {error}")
        return EXIT_REFUSED
    print(sittings.cache_report_text(sittings.cache_report(record)))
    for entry in record.get("jobs", {}).values():
        print(
            f"  {entry['job']:<32} {entry.get('status'):<10} wall {entry.get('wall_seconds')} s, "
            f"peak RAM used {entry.get('peak_ram_used_gb')} GB, {entry.get('cold_warm')}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "run", "build-sittings", "report", "recover-joined"):
        mode.add_argument(f"--{flag}", action="store_true")
    parser.add_argument("--config", default=str(plan_mod.DEFAULT_CONFIG))
    parser.add_argument(
        "--groups", nargs="+", default=None, help=f"of {', '.join(plan_mod.GROUPS)}"
    )
    parser.add_argument(
        "--cases", nargs="+", default=None, help="only these case ids (the digest covers them)"
    )
    parser.add_argument("--plan-digest", default="")
    parser.add_argument("--workdir", default="")
    parser.add_argument("--check-files", action="store_true")
    parser.add_argument("--compile", action="store_true")
    parser.add_argument("--sitting", action="append", choices=sittings.NAMES, default=[])
    parser.add_argument("--register", action="store_true")
    parser.add_argument(
        "--output-root", default="", help="folder holding the job folders (Reprocess)"
    )
    parser.add_argument("--out", default="", help="new folder for a recovery")
    parser.add_argument("--expect", nargs="+", default=[], help="CASE=FRAMES, the owner's count")
    parser.add_argument("--rating-folder", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        plan_mod.groups_of(args.groups)
    except plan_mod.PlanRefused as error:
        print("STOP: " + "; ".join(error.problems))
        return EXIT_REFUSED
    if args.dry_run:
        return dry_run(args)
    if args.run:
        return run_plan(args)
    if not args.workdir:
        print("STOP: this command needs --workdir")
        return EXIT_REFUSED
    if args.recover_joined:
        return recover_joined(args)
    return build_sittings(args) if args.build_sittings else report(args)


if __name__ == "__main__":
    sys.exit(main())
