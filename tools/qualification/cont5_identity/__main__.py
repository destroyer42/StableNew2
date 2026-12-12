"""CONT-5 commands (a qualification screen, not product work).

    python -m tools.qualification.cont5_identity plan                    # the plan, its digest, the 12 clips and their graphs
    python -m tools.qualification.cont5_identity check                   # inputs, models, driving clips, launch (no GPU)
    python -m tools.qualification.cont5_identity run --plan-digest D     # the whole run; resumable
    python -m tools.qualification.cont5_identity join --keep|--switch --reason "..."   # the look after the first two hold clips
    python -m tools.qualification.cont5_identity sitting [--register]    # the blind phone sitting from the finished clips
    python -m tools.qualification.cont5_identity read                    # opens the key; only when every answer is in
    python -m tools.qualification.cont5_identity summary                 # clips made, times, paste records (no judgement)

``run`` refuses unless ``--plan-digest`` is the digest of the frozen ``plan.json`` and our node, and refuses a changed input or
model file. It checks the app's job queue before every job and runs on a ComfyUI it starts itself; anything already listening
on its port is left alone. Exit codes: 0 ok, 1 refused, 2 the run stopped, 3 waiting for the join look, 5 finished with a clip
missing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from tools.qualification.bernini_trial import files as files_mod
from tools.qualification.bernini_trial.run import active_jobs
from tools.qualification.cont5_identity import graphs as graphs_mod
from tools.qualification.cont5_identity import plan as plan_mod
from tools.qualification.cont5_identity import run as run_mod
from tools.qualification.cont5_identity import sittings as sittings_mod

HOME = Path.home()
DEFAULT_ROOT = HOME / "qual" / "cont5"
DEFAULT_CONT3 = HOME / "qual" / "cont3" / "run"
DEFAULT_DRIVERS = HOME / "qual" / "limlong" / "motion"
DEFAULT_MODELS = HOME / "qual" / "bernini" / "models"
DEFAULT_JOBS_DB = HOME / "projects" / "StableNew-main" / "state" / "jobs.sqlite3"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_LOOK, EXIT_INCOMPLETE = 0, 1, 2, 3, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.cont5_identity", description=__doc__
    )
    p.add_argument(
        "command", choices=("plan", "check", "run", "join", "sitting", "read", "summary")
    )
    p.add_argument("--plan", default=str(plan_mod.PLAN_FILE))
    p.add_argument("--root", default=str(DEFAULT_ROOT), help="the run folder")
    p.add_argument("--cont3-run", default=str(DEFAULT_CONT3))
    p.add_argument("--drivers", default=str(DEFAULT_DRIVERS))
    p.add_argument("--models", default=str(DEFAULT_MODELS), help="the Bernini-R model folder")
    p.add_argument("--jobs-db", default=str(DEFAULT_JOBS_DB))
    p.add_argument("--plan-digest", default="")
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--keep", action="store_true")
    choice.add_argument("--switch", action="store_true")
    p.add_argument("--reason", default="")
    p.add_argument("--register", action="store_true")
    return p


def _layout(args: argparse.Namespace) -> run_mod.Layout:
    return run_mod.Layout(Path(args.root))


def _parents(plan: dict, args: argparse.Namespace) -> dict[str, Path]:
    found = plan_mod.input_files(plan, Path(args.cont3_run), Path(args.drivers))
    parents = {}
    for case in plan["cases"]:
        path, sha = found[f"{case['case']}/parent"]
        if not path.is_file() or plan_mod.file_sha256(path) != sha:
            raise plan_mod.SourceRefused(
                [f"{case['case']}: the parent clip {path} is not the plan's"]
            )
        parents[case["case"]] = path
    return parents


def cmd_plan(plan: dict) -> int:
    print(f"plan digest {plan_mod.plan_digest(plan)}")
    for step in [*run_mod.steps_of(plan), *run_mod.fallback_steps(plan)]:
        graph = run_mod.graph_for(plan, step)
        frames = step.clip.frames if step.clip else 1
        print(
            f"{step.step_id}{' setting ' + step.setting if step.setting else ''}: {frames} frames, "
            f"{step.profile} launch, graph {graphs_mod.graph_digest(graph)[:16]}"
        )
    for case in plan["cases"]:
        print(f"{case['case']} (seed {case['seed']}), asks: {case['asks']}")
        print(f"    {case['prompt']}")
    return EXIT_OK


def _ready(plan: dict, args: argparse.Namespace, layout: run_mod.Layout) -> run_mod.Runtime:
    """Everything that can be checked without a GPU: private runtime, models, inputs, driving clips, launch commands."""

    runtime = run_mod.Runtime(layout, Path(args.models), port=int(plan["run"]["port"]))
    folders = runtime.prepare()
    found = files_mod.check_models(plan, folders, cache_file=layout.hash_cache)
    print(f"models: all {len(found)} files match the plan")
    run_mod.prepare_inputs(plan, layout, Path(args.cont3_run), Path(args.drivers))
    print(f"inputs and driving clips: written to {layout.inputs}")
    for profile in sorted({step.profile for step in run_mod.steps_of(plan)}):
        print(f"{profile} launch: {' '.join(runtime.command(profile))}")
    return runtime


def cmd_check(plan: dict, args: argparse.Namespace) -> int:
    try:
        _ready(plan, args, _layout(args))
    except plan_mod.SourceRefused as exc:
        for problem in exc.problems:
            print(f"REFUSED: {problem}")
        return EXIT_REFUSED
    except run_mod.Refused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    return EXIT_OK


def cmd_run(plan: dict, args: argparse.Namespace) -> int:
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest != digest:
        print(f"REFUSED: --plan-digest must be {digest}")
        return EXIT_REFUSED
    layout = _layout(args)
    jobs_db = Path(args.jobs_db)
    try:
        runtime = _ready(plan, args, layout)
        run_mod.run_study(
            plan,
            layout,
            runtime,
            parents=_parents(plan, args),
            queue_count=lambda: active_jobs(jobs_db),
            log=lambda line: print(line, flush=True),
        )
    except plan_mod.SourceRefused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    except run_mod.Refused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    except run_mod.RunStopped as exc:
        print(f"STOPPED: {exc}")
        return EXIT_STOPPED
    except run_mod.JoinLook as exc:
        print(f"LOOK: {exc}")
        return EXIT_LOOK
    missing = run_mod.summary(plan, layout)["missing"]
    print(f"finished; clips missing: {missing or 'none'}")
    return EXIT_INCOMPLETE if missing else EXIT_OK


def cmd_join(plan: dict, args: argparse.Namespace) -> int:
    if not (args.keep or args.switch):
        print("REFUSED: say --keep or --switch")
        return EXIT_REFUSED
    try:
        check = run_mod.record_join(
            _layout(args),
            plan_mod.plan_digest(plan),
            "keep" if args.keep else "switch",
            args.reason,
        )
    except run_mod.Refused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    print(json.dumps(check, indent=1))
    return EXIT_OK


def cmd_sitting(plan: dict, args: argparse.Namespace) -> int:
    layout = _layout(args)
    sitting_dir, keys = layout.root / "sitting", layout.root / "keys"
    try:
        results = run_mod.load_results(layout, plan_mod.plan_digest(plan))
        if not sitting_dir.exists():
            built = sittings_mod.build(
                plan, layout, results, _parents(plan, args), sitting_dir, keys
            )
            print(f"built {built['items']} items")
        problems = sittings_mod.leak_problems(sitting_dir)
    except (sittings_mod.SittingRefused, run_mod.Refused) as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    except plan_mod.SourceRefused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    for problem in problems:
        print(f"LEAK: {problem}")
    if problems:
        return EXIT_REFUSED
    if args.register:
        from src.app.review_gateway_ratings import default_rating_folder

        registered = sittings_mod.register(sitting_dir / "rating_set.json", default_rating_folder())
        print(f"registered {registered}")
    return EXIT_OK


def cmd_read(plan: dict, args: argparse.Namespace) -> int:
    root = _layout(args).root
    answers = root / "sitting" / "answers" / f"{plan['sitting']['task_id']}.json"
    tallies = sittings_mod.read_answers(answers, root / "keys" / "key.json")
    result = sittings_mod.verdict(plan, tallies)
    if not result["unanswered"]:
        result["ratings"] = tallies["rated"]
    print(json.dumps(result, indent=1))
    return EXIT_OK


def cmd_summary(plan: dict, args: argparse.Namespace) -> int:
    print(json.dumps(run_mod.summary(plan, _layout(args)), indent=1))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    plan = plan_mod.load_plan(Path(args.plan))
    handlers = {
        "plan": lambda: cmd_plan(plan),
        "check": lambda: cmd_check(plan, args),
        "run": lambda: cmd_run(plan, args),
        "join": lambda: cmd_join(plan, args),
        "sitting": lambda: cmd_sitting(plan, args),
        "read": lambda: cmd_read(plan, args),
        "summary": lambda: cmd_summary(plan, args),
    }
    return handlers[args.command]()


if __name__ == "__main__":
    sys.exit(main())
