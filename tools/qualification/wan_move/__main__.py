"""MOVE-B commands (a pilot, not product work).

    python -m tools.qualification.wan_move setup [--register]            # pilot 2: the phone's Movement setup task
    python -m tools.qualification.wan_move plan --setup [ANSWERS]        # pilot 2: the plan from the submitted setups
    python -m tools.qualification.wan_move plan --inputs pictures.json   # writes <root>/plan.json, prints its digest
    python -m tools.qualification.wan_move check                         # pictures, graphs and the five model files
    python -m tools.qualification.wan_move run --run --plan-digest D --report DIR
    python -m tools.qualification.wan_move sitting [--register]          # the blind To Rate batch
    python -m tools.qualification.wan_move read --report DIR             # opens the keys; after the answers are in
    python -m tools.qualification.wan_move report --report DIR           # rewrite the report

``run`` needs both ``--run`` and the plan's digest. It waits for an empty app queue before every clip and uses a ComfyUI it
starts itself (port 8188); anything already listening there is left alone. Nothing downloads. Exit codes: 0 ok, 1 refused,
2 the run stopped, 5 finished with a clip not completed.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from src.state.output_routing import get_output_root
from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial.run import Layout, TrialRuntime, active_jobs, load_results
from tools.qualification.wan_move import plan as plan_mod
from tools.qualification.wan_move import plan2, setup_task
from tools.qualification.wan_move import run as run_mod
from tools.qualification.wan_move import sitting as sitting_mod

HOME = Path.home()
DEFAULT_ROOT = HOME / "qual" / "wan_move"
PILOT2_ROOT = Path("D:/StableNew-Assets/wan_move_pilot2")
#: Where pilot 1 put the model files; pilot 2 reads them there rather than holding a second copy.
PILOT1_MODELS = Path("D:/StableNew-Assets/wan_move_pilot/models")
DEFAULT_JOBS_DB = HOME / "projects" / "StableNew-main" / "state" / "jobs.sqlite3"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_INCOMPLETE = 0, 1, 2, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m tools.qualification.wan_move", description=__doc__)
    p.add_argument(
        "command", choices=("setup", "plan", "check", "run", "sitting", "read", "report")
    )
    p.add_argument(
        "--root", default="", help="the pilot folder; setup and plan --setup default to pilot 2's"
    )
    p.add_argument("--pool", type=int, default=setup_task.DEFAULT_POOL, help="pictures (setup)")
    p.add_argument("--output", default="", help="the Output folder the pool comes from (setup)")
    p.add_argument(
        "--from",
        dest="from_folder",
        default="",
        help="limit the pool to this subfolder of the Output folder, e.g. pipeline/adetailer (setup)",
    )
    p.add_argument("--inputs", default="", help="the pictures-and-paths file (plan)")
    p.add_argument(
        "--setup", nargs="?", const="", help="plan pilot 2 from the setup task's answers file"
    )
    p.add_argument(
        "--neutral-prompt",
        default="",
        help="add the grid-neutral arm with this prompt (plan --setup)",
    )
    p.add_argument("--report", default="", help="the report folder (run, read, report)")
    p.add_argument("--jobs-db", default=str(DEFAULT_JOBS_DB))
    p.add_argument("--plan-digest", default="")
    p.add_argument("--run", action="store_true", help="required by run: it uses the GPU")
    p.add_argument("--register", action="store_true")
    return p


class _Paths:
    def __init__(self, args: argparse.Namespace) -> None:
        self.root = Path(args.root)
        self.plan = self.root / "plan.json"
        self.layout = Layout(self.root / "run")
        self.models = self.root / "models"
        if not self.models.is_dir() and PILOT1_MODELS.is_dir():
            self.models = PILOT1_MODELS
        self.sitting = self.layout.root / "sitting"
        self.keys = self.layout.root / "keys"


def cmd_setup(args: argparse.Namespace) -> int:
    setup_dir = Path(args.root) / "setup"
    spec = setup_dir / "rating_set.json"
    if not spec.is_file():
        output = Path(args.output) if args.output else get_output_root(create=False)
        setup_task.build_setup(output, setup_dir, args.pool, args.from_folder)
        print(f"built {spec} from {output}")
    elif not args.register:
        print(f"already built: {spec}")
    if args.register:
        print(f"registered {sitting_mod.register_sitting(spec)}")
    else:
        print("not registered; run again with --register to show it in To Rate")
    return EXIT_OK


def cmd_plan(args: argparse.Namespace) -> int:
    paths = _Paths(args)
    if bool(args.inputs) == (args.setup is not None):
        print("REFUSED: plan needs --inputs or --setup")
        return EXIT_REFUSED
    if paths.layout.results.exists():
        print(f"REFUSED: {paths.layout.results} exists; use a new --root for a new plan")
        return EXIT_REFUSED
    if args.setup is None:
        plan = plan_mod.make_plan(Path(args.inputs))
    else:
        answers = Path(args.setup) if args.setup else plan2.answers_file(paths.root)
        plan = plan2.make_setup_plan(answers, neutral_prompt=args.neutral_prompt)
    atomic_write_json(paths.plan, plan, indent=1)
    for clip in plan["clips"]:
        print(f"{clip['clip_id']}: {clip['frames']} frames, seed {clip['seed']}")
    print(f"{len(plan['clips'])} clips; plan digest {plan_mod.plan_digest(plan)}")
    return EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    paths = _Paths(args)
    plan = plan_mod.load_plan(paths.plan)
    plan_mod.check_inputs(plan)
    print("pictures and graphs match the plan")
    folders = run_mod.model_folders(TrialRuntime(paths.layout, paths.models))
    found = run_mod.check_models(plan, folders, cache_file=paths.layout.hash_cache)
    for key, path in found.items():
        print(f"model {key}: {path}")
    print(f"plan digest {plan_mod.plan_digest(plan)}")
    return EXIT_OK


def _report(paths: _Paths, plan: dict, folder: str) -> Path:
    results = load_results(paths.layout, plan_mod.plan_digest(plan))
    counted = sitting_mod.tallies(paths.sitting, paths.keys)
    return sitting_mod.write_report(plan, results, counted, Path(folder))


def cmd_run(args: argparse.Namespace) -> int:
    paths = _Paths(args)
    plan = plan_mod.load_plan(paths.plan)
    digest = plan_mod.plan_digest(plan)
    if not args.run or args.plan_digest != digest or not args.report:
        print(f"REFUSED: run needs --run, --report DIR and --plan-digest {digest}")
        return EXIT_REFUSED
    plan_mod.check_inputs(plan)
    runtime = TrialRuntime(paths.layout, paths.models)
    run_mod.check_models(plan, run_mod.model_folders(runtime), cache_file=paths.layout.hash_cache)
    run_mod.prepare_inputs(plan, paths.layout)
    jobs_db = Path(args.jobs_db)
    try:
        results = run_mod.run_pilot(
            plan, paths.layout, runtime, queue_count=lambda: active_jobs(jobs_db)
        )
    except run_mod.RunStopped as exc:
        print(f"STOPPED: {exc}")
        print(f"report: {_report(paths, plan, args.report)}")
        return EXIT_STOPPED
    print(f"report: {_report(paths, plan, args.report)}")
    done = {r["clip_id"] for r in results["rows"] if r["status"] == "completed"}
    return EXIT_OK if all(c["clip_id"] in done for c in plan["clips"]) else EXIT_INCOMPLETE


def cmd_sitting(args: argparse.Namespace) -> int:
    paths = _Paths(args)
    plan = plan_mod.load_plan(paths.plan)
    results = load_results(paths.layout, plan_mod.plan_digest(plan))
    if reasons := sitting_mod.precheck(plan, results):
        target = sitting_mod.write_report(plan, results, {}, paths.layout.root / "precheck")
        print("REFUSED: " + "; ".join(reasons))
        print(f"report: {target}")
        return EXIT_REFUSED
    spec = paths.sitting / "rating_set.json"
    if not spec.is_file():
        sitting_mod.clear_copy(paths.sitting)
        built = sitting_mod.build_sitting(plan, paths.layout, results, paths.sitting, paths.keys)
        print(f"{built['items']} items ({built['missing']} clips missing)")
    elif not args.register:
        print(f"already built: {spec}")
    if args.register:
        print(f"registered {sitting_mod.register_sitting(spec)}")
    return EXIT_OK


def cmd_report(args: argparse.Namespace) -> int:
    paths = _Paths(args)
    plan = plan_mod.load_plan(paths.plan)
    if not args.report:
        print("REFUSED: --report DIR is needed")
        return EXIT_REFUSED
    if args.command == "read" and not sitting_mod.tallies(paths.sitting, paths.keys):
        print("REFUSED: there are no answers yet")
        return EXIT_REFUSED
    target = _report(paths, plan, args.report)
    print(target.read_text(encoding="utf-8"))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not args.root:
        pilot2 = args.command == "setup" or (args.command == "plan" and args.setup is not None)
        args.root = str(PILOT2_ROOT if pilot2 else DEFAULT_ROOT)
    handler = {
        "setup": cmd_setup,
        "plan": cmd_plan,
        "check": cmd_check,
        "run": cmd_run,
        "sitting": cmd_sitting,
        "read": cmd_report,
        "report": cmd_report,
    }[args.command]
    try:
        return handler(args)
    except plan_mod.SourceRefused as exc:
        for problem in exc.problems:
            print(f"REFUSED: {problem}")
        return EXIT_REFUSED
    except (run_mod.TrialRefused, sitting_mod.SittingRefused) as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
