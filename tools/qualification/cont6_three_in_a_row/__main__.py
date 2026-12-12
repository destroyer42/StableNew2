"""CONT-6 commands (a qualification screen, not product work).

    python -m tools.qualification.cont6_three_in_a_row plan                    # the plan, its digest and every job
    python -m tools.qualification.cont6_three_in_a_row check                   # inputs, models, disk, face finder, graphs (no GPU)
    python -m tools.qualification.cont6_three_in_a_row run --plan-digest D     # the whole run; resumable
    python -m tools.qualification.cont6_three_in_a_row look --stays|--returns --reason "..."   # after the first motion clip
    python -m tools.qualification.cont6_three_in_a_row sitting [--register]    # the two blind phone sittings
    python -m tools.qualification.cont6_three_in_a_row read                    # opens the keys; only when every answer is in
    python -m tools.qualification.cont6_three_in_a_row summary                 # jobs made, times, corrections (no judgement)

``run`` refuses unless ``--plan-digest`` is the digest of the frozen ``plan.json`` and our node, and refuses a changed input or
model file. It checks the app's job queue before every job and runs on a ComfyUI it starts itself; anything already listening
on its port is left alone. Exit codes: 0 ok, 1 refused, 2 the run stopped, 3 waiting for the look, 5 finished with a clip
missing.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from tools.qualification.bernini_trial import files as files_mod
from tools.qualification.bernini_trial.run import active_jobs
from tools.qualification.cont5_identity import run as cont5
from tools.qualification.cont6_three_in_a_row import face as face_mod
from tools.qualification.cont6_three_in_a_row import plan as plan_mod
from tools.qualification.cont6_three_in_a_row import run as run_mod
from tools.qualification.cont6_three_in_a_row import sittings as sittings_mod

HOME = Path.home()
DEFAULT_ROOT = HOME / "qual" / "cont6"
DEFAULT_CONT3 = HOME / "qual" / "cont3" / "run"
DEFAULT_CONT5 = HOME / "qual" / "cont5"
DEFAULT_DRIVERS = HOME / "qual" / "limlong" / "motion"
DEFAULT_MODELS = HOME / "qual" / "bernini" / "models"
DEFAULT_JOBS_DB = HOME / "projects" / "StableNew-main" / "state" / "jobs.sqlite3"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_LOOK, EXIT_INCOMPLETE = 0, 1, 2, 3, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.cont6_three_in_a_row", description=__doc__
    )
    p.add_argument(
        "command", choices=("plan", "check", "run", "look", "sitting", "read", "summary")
    )
    p.add_argument("--plan", default=str(plan_mod.PLAN_FILE))
    p.add_argument("--root", default=str(DEFAULT_ROOT), help="the run folder")
    p.add_argument("--cont3-run", default=str(DEFAULT_CONT3))
    p.add_argument("--cont5-run", default=str(DEFAULT_CONT5), help="read only")
    p.add_argument("--drivers", default=str(DEFAULT_DRIVERS))
    p.add_argument("--models", default=str(DEFAULT_MODELS), help="the Bernini-R model folder")
    p.add_argument("--face-model", default=str(face_mod.MODEL))
    p.add_argument("--face-python", default=str(face_mod.PYTHON))
    p.add_argument("--jobs-db", default=str(DEFAULT_JOBS_DB))
    p.add_argument("--plan-digest", default="")
    choice = p.add_mutually_exclusive_group()
    choice.add_argument("--stays", action="store_true")
    choice.add_argument("--returns", action="store_true")
    p.add_argument("--reason", default="")
    p.add_argument("--register", action="store_true")
    return p


def _layout(args: argparse.Namespace) -> cont5.Layout:
    return cont5.Layout(Path(args.root))


def cmd_plan(plan: dict) -> int:
    print(f"plan digest {plan_mod.plan_digest(plan)}")
    view = plan_mod.view(plan)
    for job in run_mod.steps_of(plan):
        frames = job.clip.frames if job.clip else 1
        print(f"{job.step_id}: {frames} frames, {job.profile} launch")
    for case in plan["cases"]:
        for number, hop in enumerate(case["hops"], start=1):
            print(f"{case['case']} hop {number} (seed {hop['seed']}): {hop['prompt']}")
    for parent in plan["part_b"]["parents"]:
        print(f"part B {parent['case']} from {parent['run_file']}: {parent['why']}")
        print(f"    seed {parent['seed']}: {parent['prompt']}")
    print(f"{len(view['cases'])} job cases")
    return EXIT_OK


def _study(plan: dict, args: argparse.Namespace, layout: cont5.Layout) -> run_mod.Study:
    face_model, python = Path(args.face_model), Path(args.face_python)

    def detector(pictures: Sequence[Path]) -> list:
        return face_mod.detect(
            pictures, work=layout.root / "face_finder", model=face_model, python=python
        )

    return run_mod.Study(
        plan,
        layout,
        cont3_run=Path(args.cont3_run),
        cont5_run=Path(args.cont5_run),
        drivers=Path(args.drivers),
        detector=detector,
    )


def _ready(
    plan: dict, args: argparse.Namespace, layout: cont5.Layout
) -> tuple[run_mod.Study, cont5.Runtime]:
    """Everything that can be checked without a GPU: disk, sources, models, private runtime, inputs and hand-offs, the face
    finder, every graph and the launch commands.
    """

    layout.root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(layout.root).free / 1024**3
    if free < float(plan["run"]["min_free_gb"]):
        raise cont5.Refused(f"only {free:.0f} GB free at {layout.root}")
    print(f"disk: {free:.0f} GB free")
    found = plan_mod.check_sources(
        plan,
        Path(args.cont3_run),
        Path(args.cont5_run),
        Path(args.drivers),
        Path(args.face_model),
    )
    print(f"sources: all {len(found)} read-only files match the plan")
    runtime = cont5.Runtime(layout, Path(args.models), port=int(plan["run"]["port"]))
    folders = runtime.prepare()
    models = files_mod.check_models(plan, folders, cache_file=layout.hash_cache)
    print(f"models: all {len(models)} files match the plan")
    study = _study(plan, args, layout)
    study.prepare()
    print(f"inputs, driving clips and first hand-offs: written to {layout.inputs}")
    for key, record in study.records.items():
        if record["faces"] is not None:
            print(f"face of {key}: head {record['head']}")
    jobs = run_mod.steps_of(plan)
    for job in jobs:
        graph = run_mod.build(study.view, job)
        wanted = run_mod.names(study.view, job)
        text = json.dumps(graph)
        missing = [name for name in wanted.values() if name not in text]
        if missing:
            raise cont5.Refused(f"{job.step_id}: its graph does not load {missing}")
    print(f"graphs: all {len(jobs)} build and load what is uploaded for them")
    for profile in sorted({job.profile for job in jobs}):
        print(f"{profile} launch: {' '.join(runtime.command(profile))}")
    return study, runtime


def cmd_check(plan: dict, args: argparse.Namespace) -> int:
    try:
        _ready(plan, args, _layout(args))
    except plan_mod.SourceRefused as exc:
        for problem in exc.problems:
            print(f"REFUSED: {problem}")
        return EXIT_REFUSED
    except cont5.Refused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    print("check passed")
    return EXIT_OK


def cmd_run(plan: dict, args: argparse.Namespace) -> int:
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest != digest:
        print(f"REFUSED: --plan-digest must be {digest}")
        return EXIT_REFUSED
    layout = _layout(args)
    jobs_db = Path(args.jobs_db)
    try:
        study, runtime = _ready(plan, args, layout)
        run_mod.verify_chain(plan, cont5.load_results(layout, digest))
        cont5.run_study(
            study.view,
            layout,
            runtime,
            parents={},
            steps=run_mod.steps_of(plan),
            before_step=study.before_step,
            build=run_mod.build,
            names=run_mod.names,
            collect=study.collect,
            digest=digest,
            queue_count=lambda: active_jobs(jobs_db),
            log=lambda line: print(line, flush=True),
        )
    except (plan_mod.SourceRefused, cont5.Refused) as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    except cont5.RunStopped as exc:
        print(f"STOPPED: {exc}")
        return EXIT_STOPPED
    except cont5.JoinLook as exc:
        print(f"LOOK: {exc}")
        return EXIT_LOOK
    missing = run_mod.summary(plan, layout)["missing"]
    print(f"finished; clips missing: {missing or 'none'}")
    return EXIT_INCOMPLETE if missing else EXIT_OK


def cmd_look(plan: dict, args: argparse.Namespace) -> int:
    if not (args.stays or args.returns):
        print("REFUSED: say --stays or --returns")
        return EXIT_REFUSED
    try:
        found = run_mod.record_look(
            _layout(args),
            plan_mod.plan_digest(plan),
            run_mod.STAYS if args.stays else run_mod.RETURNS,
            args.reason,
        )
    except cont5.Refused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    print(json.dumps(found, indent=1))
    return EXIT_OK


def cmd_sitting(plan: dict, args: argparse.Namespace) -> int:
    layout = _layout(args)
    problems: list[str] = []
    built_dirs = []
    try:
        results = cont5.load_results(layout, plan_mod.plan_digest(plan))
        run_mod.verify_chain(plan, results)
        for part in ("a", "b"):
            sitting_dir = layout.root / f"sitting_{part}"
            if not sitting_dir.exists():
                built = sittings_mod.build_part(plan, layout, part, results)
                print(f"part {part.upper()}: {built['items']} items, {built['clips']} clips")
            problems += sittings_mod.leak_problems(sitting_dir)
            built_dirs.append(sitting_dir)
    except (sittings_mod.SittingRefused, cont5.Refused) as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    for problem in problems:
        print(f"LEAK: {problem}")
    if problems:
        return EXIT_REFUSED
    if args.register:
        from src.app.review_gateway_ratings import default_rating_folder

        for sitting_dir in built_dirs:
            registered = sittings_mod.register(
                sitting_dir / "rating_set.json", default_rating_folder()
            )
            print(f"registered {registered}")
    return EXIT_OK


def cmd_read(plan: dict, args: argparse.Namespace) -> int:
    layout = _layout(args)
    result = sittings_mod.verdict(
        plan,
        sittings_mod.read_part(layout, plan, "a"),
        sittings_mod.read_part(layout, plan, "b"),
    )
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
        "look": lambda: cmd_look(plan, args),
        "sitting": lambda: cmd_sitting(plan, args),
        "read": lambda: cmd_read(plan, args),
        "summary": lambda: cmd_summary(plan, args),
    }
    return handlers[args.command]()


if __name__ == "__main__":
    sys.exit(main())
