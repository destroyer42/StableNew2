"""VIDEO-11 camera-control commands (a pilot, not product work).

    python -m tools.qualification.camera_control plan --inputs pictures.json --root DIR
    python -m tools.qualification.camera_control check --root DIR      # model files, graphs
    python -m tools.qualification.camera_control prepare --root DIR    # prepared pictures and Uni3C guides (CPU)
    python -m tools.qualification.camera_control run --root DIR --run --plan-digest D [--canary]
    python -m tools.qualification.camera_control sitting --root DIR --report DIR [--no-register]
    python -m tools.qualification.camera_control register --report DIR
    python -m tools.qualification.camera_control score --report DIR    # opens the keys; after the answers are in

``run`` needs ``--run`` and the plan's digest. Pause and close the app first (``tools/queue_control.py``): the harness
uses a ComfyUI it starts itself on port 8188 and leaves anything already listening there alone. Nothing downloads.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial.plan import SourceRefused
from tools.qualification.bernini_trial.run import finished, load_results
from tools.qualification.bernini_trial.sittings import SittingRefused
from tools.qualification.camera_control import graphs as graphs_mod
from tools.qualification.camera_control import plan as plan_mod
from tools.qualification.camera_control import run as run_mod
from tools.qualification.camera_control import sitting as sitting_mod

MODELS_ROOT = Path("E:/Users/rober/ComfyUI/models")
SEED = 1100
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.camera_control", description=__doc__
    )
    p.add_argument(
        "command", choices=("plan", "check", "prepare", "run", "sitting", "register", "score")
    )
    p.add_argument("--root", default="", help="the run folder")
    p.add_argument("--inputs", default="", help="the two pictures (plan)")
    p.add_argument("--report", default="", help="the report folder (sitting, register, score)")
    p.add_argument("--models-root", default=str(MODELS_ROOT))
    p.add_argument("--seed", type=int, default=SEED)
    p.add_argument("--plan-digest", default="")
    p.add_argument("--run", action="store_true", help="required by run: it uses the GPU")
    p.add_argument("--canary", action="store_true", help="run only the first clip of each arm")
    p.add_argument(
        "--no-register", action="store_true", help="build the sitting and register nothing"
    )
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root, report = Path(args.root), Path(args.report)
    needs = "report" if args.command in ("register", "score") else "root"
    if not getattr(args, needs):
        print(f"--{needs} is required", file=sys.stderr)
        return EXIT_REFUSED
    sitting_dir, keys_dir = report / "sitting", report / "keys"
    try:
        if args.command == "register":
            print(sitting_mod.register_sitting(sitting_dir / "rating_set.json"))
            return EXIT_OK
        if args.command == "score":
            found = sitting_mod.score(sitting_dir, keys_dir)
            atomic_write_json(report / "score.json", found, indent=1)
            print(json.dumps(found, indent=1))
            return EXIT_OK
        plan_file = root / "plan.json"
        if args.command == "plan":
            if plan_file.exists():
                raise SourceRefused([f"{plan_file} exists; a plan is frozen"])
            plan = plan_mod.build_plan(plan_mod.read_inputs(Path(args.inputs)), args.seed)
            root.mkdir(parents=True, exist_ok=True)
            atomic_write_json(plan_file, plan, indent=1)
            print(f"{len(plan['clips'])} clips; digest {plan_mod.plan_digest(plan)}")
            return EXIT_OK
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        layout = run_mod.Layout(root / "run")
        if args.command == "check":
            problems = plan_mod.check_model_files(Path(args.models_root))
            if problems:
                raise SourceRefused(problems)
            for clip in plan_mod.clips_of(plan):
                graphs_mod.build_graph(plan, clip)
            print(f"ok: the model files and {len(plan['clips'])} graphs")
            return EXIT_OK
        if args.command == "prepare":
            run_mod.prepare_inputs(plan, layout)
            return EXIT_OK
        if args.command == "sitting":
            found = sitting_mod.build_sitting(
                plan,
                layout,
                load_results(layout, plan_mod.plan_digest(plan)),
                sitting_dir,
                keys_dir,
            )
            print(json.dumps(found))
            if not args.no_register:
                print(sitting_mod.register_sitting(Path(found["spec"])))
            return EXIT_OK
        if not args.run or args.plan_digest != plan_mod.plan_digest(plan):
            raise run_mod.TrialRefused(
                f"run needs --run and --plan-digest {plan_mod.plan_digest(plan)}"
            )
        if problems := plan_mod.check_model_files(Path(args.models_root)):
            raise SourceRefused(problems)
        run_mod.prepare_inputs(plan, layout)
        runtime = run_mod.CameraRuntime(layout, Path(args.models_root))
        runtime.prepare()
        results = run_mod.run_screen(plan, layout, runtime, canary=args.canary)
        left = [c for c in plan_mod.clips_of(plan) if not finished(results, c.clip_id)]
        print(f"{len(plan['clips']) - len(left)} of {len(plan['clips'])} done")
        if left:
            print(f"estimated minutes left: {run_mod.estimate_minutes(results, left)}")
        return EXIT_OK
    except (SourceRefused, run_mod.TrialRefused, SittingRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except run_mod.RunStopped as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return EXIT_STOPPED


if __name__ == "__main__":
    raise SystemExit(main())
