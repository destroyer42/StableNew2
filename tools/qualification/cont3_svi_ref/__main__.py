"""CONT-3 screen commands (work package ``docs/work_packages/CONT-3_svi_identity_reference_screen.md``).

    python -m tools.qualification.cont3_svi_ref --dry-run [--plan-digest D] [--without-c]
    python -m tools.qualification.cont3_svi_ref --run --plan-digest D [--without-c] [--workdir DIR]
    python -m tools.qualification.cont3_svi_ref --build-sittings --workdir DIR [--which first|bc|ac] [--register]
    python -m tools.qualification.cont3_svi_ref --verdict --workdir DIR
    python -m tools.qualification.cont3_svi_ref --to-inbox parent|arms --plan-digest D --workdir DIR [--without-c]
    python -m tools.qualification.cont3_svi_ref --collect parent|arms --workdir DIR --output-root DIR --jobs-db FILE

``--to-inbox`` and ``--collect`` run the screen through the running app's idle-GPU batch inbox instead of ``--run``
(IDLE-GPU-100 IG-8; ``inbox.py`` has the order). They need no GPU, no preflight and no closed app.

``--dry-run`` prints the plan, its digest (and the digest without arm C), the estimated GPU time, the source pictures and
what each stage would queue, compiled offline by the headless runner's own preview (no GPU, no ComfyUI, no queue). The
hand-off frames do not exist before the parents run, so a dry run stands the crop in for each. ``--run`` refuses unless
``--plan-digest`` is the digest of the plan it would run, then runs the stages on ``eval_suite_acceptance`` one after the
other; the app must be closed (the runner refuses otherwise). ``--build-sittings`` and ``--verdict`` read the finished run.

Exit codes: 0 ok, 1 refused (digest, sources, an existing work folder), 2 device loss, 3 refused at preflight, 4 a suite is
not queueable, 5 a stage was stopped by a runner rule.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from tools.acceptance import eval_suite_acceptance as headless
from tools.qualification.cont3_svi_ref import inbox as inbox_mod
from tools.qualification.cont3_svi_ref import plan as plan_mod
from tools.qualification.cont3_svi_ref import sittings, stages, verdict

HOME = Path.home()
DEFAULT_LABELS = HOME / "qual" / "source_labels" / "source_labels.json"
DEFAULT_SOURCE_DIRS = (HOME / "qual" / "overnight-20261129" / "inputs",)
DEFAULT_WORKDIR = HOME / "qual" / "cont3" / "run"
#: Exit codes of the headless runner after which the screen stops (device loss, preflight refusal, bad suite, a rule stop).
HALTING = {2, 3, 4, 5}
EXIT_REFUSED, EXIT_SUITE = 1, 4


def _plan_for(args: argparse.Namespace) -> dict[str, Any]:
    plan = plan_mod.load_plan()
    return plan_mod.without_arm_c(plan) if args.without_c else plan


def describe(plan: dict[str, Any]) -> list[str]:
    low, high = plan_mod.estimate_minutes(plan)
    return [
        f"CONT-3 screen plan: {len(plan['cases'])} pictures, stages {', '.join(plan_mod.stages_of(plan))}, "
        f"{plan_mod.job_count(plan)} jobs",
        f"plan digest:          {plan_mod.plan_digest(plan)}",
        f"estimated GPU time:   {low} to {high} min (about {low / 60:.1f} to {high / 60:.1f} h; app closed)",
    ]


def _prepare(args: argparse.Namespace, plan: dict[str, Any], folder: Path) -> list[Any] | None:
    try:
        return plan_mod.prepare_sources(
            plan,
            folder,
            Path(args.label_file) if args.label_file else DEFAULT_LABELS,
            [Path(d) for d in args.source_dir] or list(DEFAULT_SOURCE_DIRS),
        )
    except plan_mod.SourceRefused as exc:
        print("STOP: the sources are not as the plan names them:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return None


def dry_run(args: argparse.Namespace) -> int:
    plan = _plan_for(args)
    digest = plan_mod.plan_digest(plan)
    full = plan_mod.load_plan()
    print("\n".join(describe(plan)))
    print(f"digest without arm C: {plan_mod.plan_digest(plan_mod.without_arm_c(full))}")
    if args.plan_digest:
        print(
            f"--plan-digest {'matches' if args.plan_digest == digest else 'DOES NOT MATCH'} this plan"
        )
    work = Path(args.workdir or DEFAULT_WORKDIR.with_name("dry"))
    prepared = _prepare(args, plan, work / "sources")
    if prepared is None:
        return EXIT_REFUSED
    sources = {item.case_id: item for item in prepared}
    print(
        f"sources: {len(sources)} resolved by SHA-256, crops identical to the plan's ({work / 'sources'})"
    )
    status = 0
    stand_in = stages.stand_in_handoffs(sources)
    for stage in plan_mod.stages_of(plan):
        suite_path = stages.build_suite(plan, stage, sources, stand_in, work / "suites")
        print(
            f"\n== stage {stage}: {suite_path.name}"
            + ("" if stage == "parent" else " (stand-in hand-off frames)")
        )
        try:
            headless.validate_suite(suite_path)
            output = work / "preview" / stage / "output"
            output.mkdir(parents=True, exist_ok=True)
            queued = headless.make_controller(None, output).preview_eval_run(suite_path)
        except headless.SuiteRefused as exc:
            print("not queueable:\n" + "\n".join(f"  - {p}" for p in exc.problems))
            status = EXIT_SUITE
            continue
        print(headless.dry_run_text(queued))
        status = status or (0 if queued.eligible else EXIT_SUITE)
    return status


def run_screen(args: argparse.Namespace, runner: Any = None) -> int:
    runner = runner or headless.main
    plan = _plan_for(args)
    digest = plan_mod.plan_digest(plan)
    print("\n".join(describe(plan)))
    if args.plan_digest != digest:
        print(
            f"STOP: --plan-digest {args.plan_digest!r} is not the digest of this plan; nothing was run."
        )
        return EXIT_REFUSED
    work = Path(args.workdir or DEFAULT_WORKDIR)
    if work.exists() and any(work.iterdir()):
        print(f"STOP: {work} is not empty; a run is never started over another's evidence.")
        return EXIT_REFUSED
    prepared = _prepare(args, plan, work / "sources")
    if prepared is None:
        return EXIT_REFUSED
    sources = {item.case_id: item for item in prepared}
    handoffs: dict[str, dict[str, Any]] = {}
    codes: dict[str, int] = {}
    excluded: dict[str, str] = {}
    for stage in plan_mod.stages_of(plan):
        stage_dir = work / "stages" / stage
        try:
            suite = stages.build_suite(plan, stage, sources, handoffs, work / "suites")
        except ValueError as exc:
            print(f"STOP: {exc}")
            codes[stage] = EXIT_SUITE
            break
        print(f"\n== stage {stage}: {suite}")
        codes[stage] = stages.run_stage(suite, stage_dir, runner)
        try:
            status_of, frames_of, repository = stages.repository_readers(stage_dir)
            try:
                record = stages.collect_stage(
                    stage_dir, sequence=stage != "parent", status_of=status_of, frames_of=frames_of
                )
            finally:
                repository.close()
            if stage == "parent":
                handoffs, excluded = stages.choose_handoffs(record, work / "handoff")
                print(
                    f"hand-off frames chosen for {len(handoffs)} of {len(plan['cases'])}; left out: {excluded}"
                )
        except (OSError, ValueError, FileNotFoundError) as exc:
            print(f"the {stage} stage left no readable record: {type(exc).__name__}: {exc}")
        if codes[stage] in HALTING:
            print(
                f"STOP: stage {stage} ended with exit code {codes[stage]}; later stages were not run."
            )
            break
    summary = {"plan_digest": digest, "exit_codes": codes, "excluded": excluded}
    work.mkdir(parents=True, exist_ok=True)
    (work / "screen.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"\nscreen record: {work / 'screen.json'}\nnext: --build-sittings --workdir {work}")
    return max(codes.values(), default=EXIT_REFUSED)


def to_inbox(args: argparse.Namespace) -> int:
    """Write one phase of the screen as a batch for the running app. Plans and checks only."""

    plan = _plan_for(args)
    digest = plan_mod.plan_digest(plan)
    print("\n".join(describe(plan)))
    if args.plan_digest != digest:
        print(
            f"STOP: --plan-digest {args.plan_digest!r} is not the digest of this plan; nothing was written."
        )
        return EXIT_REFUSED
    if not args.workdir:
        print("STOP: --to-inbox needs --workdir (under a root the app allows for batch sources)")
        return EXIT_REFUSED
    phase = args.to_inbox
    work = Path(args.workdir)
    if phase == "parent" and work.exists() and any(work.iterdir()):
        print(f"STOP: {work} is not empty; a run is never started over another's evidence.")
        return EXIT_REFUSED
    handoffs: dict[str, dict[str, Any]] = {}
    if phase == "arms":
        try:
            recorded = json.loads((work / "handoff" / "handoff.json").read_text(encoding="utf-8"))
            handoffs = recorded["handoffs"]
        except (OSError, ValueError, KeyError):
            print(
                "STOP: no hand-off frames yet; run --collect parent after the parent batch finished."
            )
            return EXIT_REFUSED
    prepared = _prepare(args, plan, work / "sources")
    if prepared is None:
        return EXIT_REFUSED
    sources = {item.case_id: item for item in prepared}
    suites = {}
    try:
        for stage in inbox_mod.phase_stages(plan, phase):
            suites[stage] = stages.build_suite(plan, stage, sources, handoffs, work / "suites")
            headless.validate_suite(suites[stage])
        target, record = inbox_mod.write_phase(
            plan,
            phase,
            suites,
            work=work,
            inbox_root=Path(args.inbox_root) if args.inbox_root else None,
            source_roots=args.source_root,
        )
    except (ValueError, OSError, headless.SuiteRefused) as exc:
        print(f"STOP: nothing was handed over: {exc}")
        return EXIT_SUITE
    print(f"batch {record['batch_id']} written: {target}")
    return 0


def collect(args: argparse.Namespace) -> int:
    """Read a finished phase back by job id and write the same records ``--run`` writes."""

    if not (args.workdir and args.output_root and args.jobs_db):
        print("STOP: --collect needs --workdir, --output-root and --jobs-db")
        return EXIT_REFUSED
    plan = _plan_for(args)
    try:
        results = inbox_mod.collect_phase(
            plan,
            args.collect,
            work=Path(args.workdir),
            output_root=Path(args.output_root),
            jobs_db=Path(args.jobs_db),
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    for stage, record in results.items():
        if stage == "handoffs":
            print(
                f"hand-off frames chosen for {len(record['handoffs'])}; left out: {record['excluded']}"
            )
        else:
            states = [job["status"] for job in record["jobs"]]
            print(f"stage {stage}: {states.count('completed')} of {len(states)} completed")
    return 0


def _load_run(work: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Path]]:
    plan = plan_mod.load_plan()
    records = {
        stage: json.loads((work / "stages" / stage / "stage.json").read_text(encoding="utf-8"))
        for stage in plan_mod.STAGES
        if (work / "stages" / stage / "stage.json").is_file()
    }
    handoffs = json.loads((work / "handoff" / "handoff.json").read_text(encoding="utf-8"))[
        "handoffs"
    ]
    pictures = {path.stem: path for path in (work / "sources").glob("*.png")}
    return plan, records, handoffs, pictures


def build_sittings(args: argparse.Namespace) -> int:
    work = Path(args.workdir)
    plan, records, handoffs, pictures = _load_run(work)
    pair = {"first": ("a", "b"), "bc": ("b", "c"), "ac": ("a", "c")}[args.which]
    try:
        missing = [arm.upper() for arm in pair if arm.upper() not in records]
        if missing:
            raise sittings.SittingRefused(f"the run has no stage record for {', '.join(missing)}")
        clips = sittings.build_rating_clips(plan, records, handoffs, work / "clips", arms=pair)
        both = {case: arms for case, arms in clips.items() if len(arms) == 2}
        folder = work / "sittings" / args.which
        if folder.exists():
            raise sittings.SittingRefused(
                f"{folder} exists; sittings are never rebuilt over their answers"
            )
        task = sittings.PAIRS_TASK if args.which == "first" else sittings.FOLLOW_UP_TASKS[pair]
        built = [
            sittings.build_pairs_sitting(
                both,
                pictures,
                pair[0],
                pair[1],
                folder / "pairs",
                task_id=task,
                title=f"CONT-3 pairs ({args.which})",
            )
        ]
        if args.which == "first":
            built.append(
                sittings.build_same_person_sitting(clips, pictures, pair, folder / "same_person")
            )
    except (sittings.SittingRefused, FileExistsError, ValueError, KeyError) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    print(
        f"{len(both)} complete pair(s); {len(clips) - len(both)} case(s) have a clip for one arm only"
    )
    for item in built:
        print(f"built {item['task_id']}: {item['spec']}")
        if args.register:
            print("  registered:", sittings.register(Path(item["spec"]), _rating_folder(args)))
        else:
            print(f"  register with: python -m tools.review_gateway_rating register {item['spec']}")
    return 0


def _rating_folder(args: argparse.Namespace) -> Path:
    if args.rating_folder:
        return Path(args.rating_folder)
    from src.app.review_gateway_ratings import default_rating_folder

    return Path(default_rating_folder())


def print_verdict(args: argparse.Namespace) -> int:
    work = Path(args.workdir) / "sittings" / "first"
    try:
        ab = verdict.tally_pairs(
            work / "pairs" / "pairwise.csv", work / "pairs" / "pairwise_key.json"
        )
        same = verdict.tally_same_person(
            work / "same_person" / "answers" / f"{sittings.SAME_PERSON_TASK}.json",
            work / "same_person" / "same_person_key.json",
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"STOP: the sittings are not rated yet or unreadable: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    result = verdict.screen_verdict(ab, same)
    for name, (holds, miss) in result.lines.items():
        print(f"  {name}: {'holds' if holds else f'misses by {miss}'}")
    print(f"B against A: {result.outcome}" + "".join(f"; {reason}" for reason in result.reasons))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "run", "build-sittings", "verdict"):
        mode.add_argument(f"--{flag}", action="store_true")
    mode.add_argument("--to-inbox", choices=inbox_mod.PHASES, default="")
    mode.add_argument("--collect", choices=inbox_mod.PHASES, default="")
    parser.add_argument("--inbox-root", default="")
    parser.add_argument("--source-root", action="append", default=[])
    parser.add_argument("--output-root", default="")
    parser.add_argument("--jobs-db", default="")
    parser.add_argument("--plan-digest", default="")
    parser.add_argument(
        "--without-c", action="store_true", help="plan without arm C (its own digest)"
    )
    parser.add_argument("--workdir", default="")
    parser.add_argument("--label-file", default="")
    parser.add_argument("--source-dir", action="append", default=[])
    parser.add_argument("--which", choices=("first", "bc", "ac"), default="first")
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--rating-folder", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if args.dry_run:
        return dry_run(args)
    if args.run:
        return run_screen(args)
    if args.to_inbox:
        return to_inbox(args)
    if args.collect:
        return collect(args)
    if args.build_sittings:
        if not args.workdir:
            print("STOP: --build-sittings needs --workdir")
            return EXIT_REFUSED
        return build_sittings(args)
    if not args.workdir:
        print("STOP: --verdict needs --workdir")
        return EXIT_REFUSED
    return print_verdict(args)


if __name__ == "__main__":
    sys.exit(main())
