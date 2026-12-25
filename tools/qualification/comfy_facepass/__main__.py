"""The face pass comparison of section 9. Every command takes ``--dry``, which starts nothing and writes nothing.

    python -m tools.qualification.comfy_facepass plan --root DIR --folder PICTURES [--folder ...] --settings pass.json [--character-lora NAME ...]
    python -m tools.qualification.comfy_facepass run --root DIR --forge-profile forge.json --run --plan-digest D
    python -m tools.qualification.comfy_facepass collect --root DIR
    python -m tools.qualification.comfy_facepass sitting --root DIR --key-file FILE [--task-id ID]
    python -m tools.qualification.comfy_facepass score --root DIR --key-file FILE

The Klein trial (``klein.py``) uses the same commands; only its plan is made in another way, from a list of pictures to make:

    python -m tools.qualification.comfy_facepass plan --root DIR --klein-cases cases.json --settings pass.json

``--root`` and ``--key-file`` must be outside the repository: they hold picture paths, prompts and the key.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial.sittings import SittingRefused
from tools.qualification.comfy_facepass import checks, klein, sitting
from tools.qualification.comfy_facepass import plan as plan_mod
from tools.qualification.comfy_facepass import run as run_mod

REPOSITORY = Path(__file__).resolve().parents[3]
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED = 0, 1, 2
#: Guesses for one Forge or ComfyUI pass and one start of an engine; the run records the real times.
PASS_SECONDS, START_SECONDS, WHOLE_SECONDS = 75, 150, 240


def estimate_minutes(plan: dict) -> int:
    if klein.is_klein(plan):
        return klein.estimate_minutes(plan)
    passes = 2 * len(plan["cases"]) + len(plan_mod.BLOCKS)
    whole = len(plan_mod.whole_job_cases(plan))
    return round((passes * PASS_SECONDS + 4 * START_SECONDS + whole * WHOLE_SECONDS) / 60)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.comfy_facepass",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("command", choices=("plan", "run", "collect", "sitting", "score"))
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--folder", type=Path, action="append", default=[])
    p.add_argument(
        "--settings", type=Path, help="the pass settings, as the adetailer stage takes them"
    )
    p.add_argument("--klein-cases", type=Path, help="the Klein trial: a list of pictures to make")
    p.add_argument("--character-lora", action="append", default=[])
    p.add_argument(
        "--forge-profile", type=Path, help="command, working_dir, env_overrides, endpoint"
    )
    p.add_argument("--key-file", type=Path)
    p.add_argument(
        "--task-id", default=sitting.TASK_ID, help="a new one for each sitting that is rated"
    )
    p.add_argument("--plan-digest", default="")
    p.add_argument("--run", action="store_true", help="required by run: it uses the GPU")
    p.add_argument("--dry", action="store_true")
    return p


def _outside(*paths: Path | None) -> None:
    for path in paths:
        if path is not None and path.resolve().is_relative_to(REPOSITORY):
            raise plan_mod.PlanRefused(f"{path} is inside the repository")


def _load(root: Path) -> dict:
    path = root / "plan.json"
    if not path.is_file():
        raise plan_mod.PlanRefused(f"there is no plan in {root}")
    return json.loads(path.read_text(encoding="utf-8"))


def _plan(args: argparse.Namespace) -> None:
    if (args.root / "plan.json").exists():
        raise plan_mod.PlanRefused(f"{args.root} has a plan; a plan is frozen")
    if args.klein_cases is not None:
        if not args.settings:
            raise plan_mod.PlanRefused("plan needs --settings")
        plan = klein.build_plan(
            klein.read_cases(args.klein_cases),
            json.loads(args.settings.read_text(encoding="utf-8")),
        )
        if not args.dry:
            args.root.mkdir(parents=True, exist_ok=True)
            atomic_write_json(args.root / "plan.json", plan, indent=1)
        print(f"{len(plan['cases'])} pictures, {len(klein.jobs(plan))} jobs")
        print(f"about {estimate_minutes(plan)} GPU minutes (a guess)")
        print(f"digest {plan_mod.plan_digest(plan)}")
        return
    if not args.folder or not args.settings or not all(f.is_dir() for f in args.folder):
        raise plan_mod.PlanRefused("plan needs --settings and at least one existing --folder")
    settings = json.loads(args.settings.read_text(encoding="utf-8"))
    if args.dry:
        print(
            f"dry: would pick from {len(args.folder)} folder(s) and write {args.root / 'plan.json'}"
        )
        print(plan_mod.RULES["text"])
        return
    plan = plan_mod.build_plan(
        args.folder, settings, args.character_lora, detect=plan_mod.app_detector()
    )
    args.root.mkdir(parents=True, exist_ok=True)
    atomic_write_json(args.root / "plan.json", plan, indent=1)
    print(f"{len(plan['cases'])} pictures; could not fill: {plan['unfilled']}")
    print(f"skipped, model not known as SDXL: {plan['skipped_not_sdxl']}")
    print(f"about {estimate_minutes(plan)} GPU minutes (a guess)")
    print(f"digest {plan_mod.plan_digest(plan)}")


def _run(args: argparse.Namespace) -> None:
    plan = _load(args.root)
    plan_mod.require_full(plan)
    digest = plan_mod.plan_digest(plan)
    if args.dry:
        results = run_mod.load_results(args.root, plan)
        done = {r["job_id"] for r in results["rows"]}
        for name, engine, jobs in run_mod.blocks(plan):
            left = sum(j["job_id"] not in done for j in jobs)
            print(f"{name} {engine}: {left} of {len(jobs)} to run")
        print(f"about {estimate_minutes(plan)} GPU minutes for all (a guess); digest {digest}")
        return
    if not args.run or args.plan_digest != digest or args.forge_profile is None:
        raise plan_mod.PlanRefused(f"run needs --run, --forge-profile and --plan-digest {digest}")
    profile = json.loads(args.forge_profile.read_text(encoding="utf-8"))
    run_mod.run_all(plan, args.root, run_mod.AppEngines(plan, args.root, profile))


def _after(args: argparse.Namespace) -> None:
    plan = _load(args.root)
    trial = klein if klein.is_klein(plan) else sitting
    found = (klein if klein.is_klein(plan) else checks).collect(
        plan, run_mod.load_results(args.root, plan)
    )
    if args.command == "collect":
        if not args.dry:
            atomic_write_json(args.root / "checks.json", found, indent=1)
        print(json.dumps(found, indent=1))
        return
    if args.key_file is None:
        raise plan_mod.PlanRefused(f"{args.command} needs --key-file")
    folder = args.root / "sitting"
    if args.command == "sitting":
        if not found["passed"]:
            raise plan_mod.PlanRefused("the machine checks have not passed; see collect")
        if args.dry:
            pairs = len(plan["cases"]) * len(plan.get("arms") or (1,))
            print(f"dry: would build {pairs} pairs in {folder}")
            return
        made = trial.build_sitting(
            plan, run_mod.load_results(args.root, plan), folder, args.key_file, args.task_id
        )
        print(json.dumps(made))
        return
    if not args.key_file.is_file():
        if args.dry:
            print(f"dry: would score {folder} once the sitting is built and answered")
            return
        raise plan_mod.PlanRefused(
            f"there is no key file at {args.key_file}; build the sitting first"
        )
    result = trial.score(plan, sitting.read_answers(folder, args.key_file), found["passed"])
    if not args.dry:
        atomic_write_json(args.root / "score.json", result, indent=1)
    print(json.dumps(result, indent=1))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _outside(args.root, args.key_file)
        {"plan": _plan, "run": _run}.get(args.command, _after)(args)
        return EXIT_OK
    except (plan_mod.PlanRefused, SittingRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except run_mod.RunStopped as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return EXIT_STOPPED


if __name__ == "__main__":
    raise SystemExit(main())
