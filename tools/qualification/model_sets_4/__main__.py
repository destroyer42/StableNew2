"""MODEL-SETS-4 commands (a pilot, not product work). ``--test`` is ``vae``, ``lightning``, ``control`` or ``orbit``.

    python -m tools.qualification.model_sets_4 check [--test T] [--root DIR]    # the files; with a plan also its graphs
    python -m tools.qualification.model_sets_4 plan --root DIR [--test T] [--inputs pictures.json] [--strengths 0.65,1.0]
    python -m tools.qualification.model_sets_4 run --test T --root DIR --run --plan-digest D [--canary]
    python -m tools.qualification.model_sets_4 sitting --test T --root DIR      # builds it and registers nothing
    python -m tools.qualification.model_sets_4 register --test T --root DIR
    python -m tools.qualification.model_sets_4 score --test T --root DIR        # opens the keys; after the answers are in

``--root`` holds one folder for each test, so each runs alone. ``plan`` without ``--test`` plans all four and prints a time
estimate for each; it needs ``--inputs`` (``{"pictures": [four paths]}``) for ``orbit``. ``run`` needs ``--run`` and the plan's
digest, does only what is not done yet, and uses a ComfyUI it starts itself on port 8188: pause and close the app first
(``tools/queue_control.py``). Nothing downloads.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial.plan import SourceRefused
from tools.qualification.bernini_trial.run import load_results
from tools.qualification.bernini_trial.sittings import SittingRefused
from tools.qualification.model_sets_4 import graphs as graphs_mod
from tools.qualification.model_sets_4 import plan as plan_mod
from tools.qualification.model_sets_4 import run as run_mod
from tools.qualification.model_sets_4 import sitting as sitting_mod

MODELS_ROOT = Path("E:/Users/rober/ComfyUI/models")
WEBUI_MODELS = Path("C:/Users/rob/stable-diffusion-webui/models")
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.model_sets_4",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("command", choices=("check", "plan", "run", "sitting", "register", "score"))
    p.add_argument("--test", choices=plan_mod.TESTS)
    p.add_argument("--root", type=Path)
    p.add_argument("--inputs", type=Path, help="the four start pictures (plan of orbit)")
    p.add_argument("--strengths", default="", help="control strengths (plan of control)")
    p.add_argument("--models-root", type=Path, default=MODELS_ROOT)
    p.add_argument("--webui-models", type=Path, default=WEBUI_MODELS)
    p.add_argument("--plan-digest", default="")
    p.add_argument("--run", action="store_true", help="required by run: it uses the GPU")
    p.add_argument("--canary", action="store_true", help="only the jobs of the first case")
    return p


def _load(root: Path, test: str) -> dict:
    path = root / test / "plan.json"
    if not path.is_file():
        raise SourceRefused([f"there is no plan for {test} in {root}"])
    return json.loads(path.read_text(encoding="utf-8"))


def _plan(args: argparse.Namespace, tests: Sequence[str]) -> None:
    strengths = [float(s) for s in args.strengths.split(",")] if args.strengths else None
    plans = {}
    for test in tests:
        if (args.root / test / "plan.json").exists():
            raise SourceRefused([f"{test} has a plan in {args.root}; a plan is frozen"])
        plans[test] = plan_mod.build_plan(
            test,
            webui_models=args.webui_models,
            inputs=args.inputs,
            strengths=strengths or plan_mod.STRENGTHS,
        )
    for test, plan in plans.items():
        (args.root / test).mkdir(parents=True, exist_ok=True)
        atomic_write_json(args.root / test / "plan.json", plan, indent=1)
        found = plan_mod.estimate(plan)
        print(f"{test}: {found['jobs']} jobs, about {found['minutes']} min ({found['basis']})")
        print(f"  rule: {plan['rule']['text']}")
        print(f"  digest {plan_mod.plan_digest(plan)}")


def _check(args: argparse.Namespace, tests: Sequence[str]) -> None:
    problems = [p for test in tests for p in plan_mod.file_problems(test, args.models_root)]
    for test in tests:
        if args.root is None or not (args.root / test / "plan.json").is_file():
            print(f"{test}: no plan, so only its new files are checked")
            continue
        plan = _load(args.root, test)
        layout = run_mod.Layout(args.root / test / "run")
        folders = run_mod.CameraRuntime(layout, args.models_root).prepare()
        found: set[str] = set()
        for job in plan_mod.jobs_of(plan):
            found.update(graphs_mod.missing_files(graphs_mod.build_graph(plan, job), folders))
        problems += [f"{test}: {line}" for line in sorted(found)]
    if problems:
        raise SourceRefused(problems)
    print("ok: " + ", ".join(tests))


def _run(args: argparse.Namespace) -> None:
    plan = _load(args.root, args.test)
    digest = plan_mod.plan_digest(plan)
    if not args.run or args.plan_digest != digest:
        raise run_mod.TrialRefused(f"run needs --run and --plan-digest {digest}")
    _check(args, [args.test])
    layout = run_mod.Layout(args.root / args.test / "run")
    run_mod.prepare_inputs(plan, layout)
    runtime = run_mod.CameraRuntime(layout, args.models_root)
    runtime.prepare()
    results = run_mod.run_test(plan, layout, runtime, canary=args.canary)
    left = run_mod.left_over(plan, results)
    print(f"{len(plan['jobs']) - len(left)} of {len(plan['jobs'])} done")
    if left:
        print(f"minutes left, from this run: {run_mod.estimate_left(plan, results, left)}")


def _score(args: argparse.Namespace, plan: dict, folder: Path) -> None:
    results = load_results(run_mod.Layout(folder / "run"), plan_mod.plan_digest(plan))
    measured = sitting_mod.measure(plan, results)
    answers = sitting_mod.read_answers(plan, folder / "sitting", folder / "keys")
    found = {
        "test": plan["test"],
        "rule": plan["rule"]["text"],
        **sitting_mod.score_answers(plan, answers, measured),
        "measured": measured,
    }
    atomic_write_json(folder / "score.json", found, indent=1)
    print(json.dumps(found, indent=1))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    tests = [args.test] if args.test else list(plan_mod.TESTS)
    if args.command != "check" and args.root is None:
        print("--root is required", file=sys.stderr)
        return EXIT_REFUSED
    if args.command not in ("check", "plan") and not args.test:
        print("--test is required", file=sys.stderr)
        return EXIT_REFUSED
    try:
        if args.command == "check":
            _check(args, tests)
        elif args.command == "plan":
            _plan(args, tests)
        elif args.command == "run":
            _run(args)
        else:
            folder = args.root / args.test
            plan = _load(args.root, args.test)
            if args.command == "register":
                print(sitting_mod.register_sitting(folder / "sitting" / "rating_set.json"))
            elif args.command == "score":
                _score(args, plan, folder)
            else:
                layout = run_mod.Layout(folder / "run")
                results = load_results(layout, plan_mod.plan_digest(plan))
                print(
                    json.dumps(
                        sitting_mod.build_sitting(
                            plan, layout, results, folder / "sitting", folder / "keys"
                        )
                    )
                )
        return EXIT_OK
    except (SourceRefused, run_mod.TrialRefused, SittingRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except run_mod.RunStopped as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return EXIT_STOPPED


if __name__ == "__main__":
    raise SystemExit(main())
