"""python -m tools.qualification.magref_screen plan|run|sitting|report --root DIR.

Run also needs --run and the digest. Sitting checks comparability before any build or
registration, including existing specs; refusal exits 2 without changing sitting evidence.
Sitting and report write reasons to <root>/run/precheck/report.md. This v1 protocol
is held because only the today arm has a driver video. Report never registers a task.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from tools.qualification.bernini_trial.run import Layout, TrialRuntime
from tools.qualification.bernini_trial.sittings import register
from tools.qualification.magref_screen import screen
from tools.qualification.wan_move import run as wan_run

HOME = Path.home()
CONT6_PLAN = Path("tools/qualification/cont6_three_in_a_row/plan.json")
CONT3_RUN = HOME / "qual" / "cont3" / "run"
MAGREF_DIR = Path("D:/StableNew-Assets/magref")


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tools.qualification.magref_screen")
    p.add_argument("command", choices=("plan", "run", "sitting", "report"))
    p.add_argument("--root", required=True)
    p.add_argument("--plan-digest", default="")
    p.add_argument("--run", action="store_true", help="required by run: it uses the GPU")
    p.add_argument("--register", action="store_true")
    args = p.parse_args(argv)
    root = Path(args.root)
    plan_file, layout = root / "plan.json", Layout(root / "run")
    if args.command == "plan":
        plan = screen.make_plan(CONT6_PLAN, CONT3_RUN, root / "models")
        root.mkdir(parents=True, exist_ok=True)
        plan_file.write_text(json.dumps(plan, indent=1), encoding="utf-8")
        print(f"plan digest: {screen.plan_digest(plan)}")
        return 0
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    if args.command == "run":
        digest = screen.plan_digest(plan)
        if not args.run or args.plan_digest != digest:
            print(f"REFUSED: run needs --run and --plan-digest {digest}")
            return 2
        runtime = TrialRuntime(layout, screen.private_models_root(plan, MAGREF_DIR))
        wan_run.check_models(plan, wan_run.model_folders(runtime), cache_file=layout.hash_cache)
        screen.prepare_inputs(plan, layout)
        try:
            screen.run_clips(plan, layout, runtime)
        except wan_run.RunStopped as exc:
            print(f"STOPPED: {exc}")
            return 3
        return 0
    results = json.loads(layout.results.read_text(encoding="utf-8"))
    report = screen.write_report(plan, results, layout.root / "precheck")
    print(f"report: {report}")
    if args.command == "report":
        return 0
    if reasons := screen.precheck(plan, results):
        print("REFUSED: " + "; ".join(reasons))
        return 2
    sitting, keys = layout.root / "sitting", layout.root / "keys"
    try:
        info = screen.build_sitting(plan, results, sitting, keys)
    except BaseException:
        screen.clear_copy(sitting)
        raise
    print(info)
    if args.register:
        from src.app.review_gateway_ratings import default_rating_folder

        print(register(Path(info["spec"]), default_rating_folder()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
