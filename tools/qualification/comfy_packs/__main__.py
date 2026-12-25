"""The owner's prompt packs on ComfyUI against Forge. Every command takes ``--dry``, which starts and writes nothing.

    python -m tools.qualification.comfy_packs plan --root DIR [--face-pass pack|off] [--prompts [FILE]]
    python -m tools.qualification.comfy_packs run --root DIR --dry
    python -m tools.qualification.comfy_packs run --root DIR --part 1 --forge-profile forge.json --run --plan-digest D
    python -m tools.qualification.comfy_packs collect --root DIR
    python -m tools.qualification.comfy_packs sitting --root DIR --part 1 --key-dir KEYS [--pairs N]
    python -m tools.qualification.comfy_packs verdict --root DIR --key-dir KEYS

``--prompts`` gives every pair plain positive words (the kept file, or FILE) in place of the pack's own.
``--root`` and ``--key-dir`` must be outside the repository: they hold pack names, prompts, pictures and the key. A file
named ``stop`` in ``--root`` ends a run after the current job.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from src.utils.atomic_io import atomic_write_json
from tools.qualification.bernini_trial.sittings import SittingRefused
from tools.qualification.comfy_facepass.__main__ import (
    EXIT_OK,
    EXIT_REFUSED,
    EXIT_STOPPED,
    _load,
    _outside,
)
from tools.qualification.comfy_packs import checks, plain, sitting
from tools.qualification.comfy_packs import plan as plan_mod
from tools.qualification.comfy_packs import run as run_mod
from tools.qualification.comfy_packs import verdict as verdict_mod


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.comfy_packs",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("command", choices=("plan", "run", "collect", "sitting", "verdict"))
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--face-pass", choices=plan_mod.FACE_PASS, default="pack")
    p.add_argument("--part", type=int)
    p.add_argument(
        "--prompts",
        type=Path,
        nargs="?",
        const=plain.KEPT_PROMPTS,
        help="plan: plain positive words, one per line, in place of the packs' own",
    )
    p.add_argument(
        "--forge-profile", type=Path, help="command, working_dir, env_overrides, endpoint"
    )
    p.add_argument("--key-dir", type=Path)
    p.add_argument(
        "--pairs", type=int, help="sitting: build sets from a fixed choice of so many pairs"
    )
    p.add_argument("--plan-digest", default="")
    p.add_argument("--run", action="store_true", help="required by run: it uses the GPU")
    p.add_argument("--dry", action="store_true")
    return p


def _print_parts(plan: dict) -> None:
    for part in plan["parts"]:
        names = " then ".join(checks.NAMES[engine] for engine in part["engines"])
        print(
            f"part {part['part']}: {len(part['pairs'])} pairs, {names}, "
            f"about {part['minutes']} GPU minutes (calculated)"
        )


def _plan(args: argparse.Namespace, source: plan_mod.PackSource | None = None) -> None:
    if (args.root / "plan.json").exists():
        raise plan_mod.PlanRefused(f"{args.root} has a plan; a plan is frozen")
    prompts = plain.read_prompts(args.prompts) if args.prompts else None
    source = source or plan_mod.LivePacks(args.root.resolve() / "output")
    plan = plan_mod.build_plan(source, face_pass=args.face_pass, prompts=prompts)
    if not args.dry:
        args.root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(args.root / "plan.json", plan, indent=1)
    for item in plan["left_out"]:
        print(f"left out: {item['pack']}: {item['reason']}")
    print(f"{len(plan['pairs'])} packs in the plan, {len(plan['left_out'])} left out")
    _print_parts(plan)
    total = round(sum(part["minutes"] for part in plan["parts"]), 1)
    print(f"{len(plan['pairs'])} pairs, about {total} GPU minutes in all (calculated)")
    print("dry: nothing written" if args.dry else f"digest {plan_mod.plan_digest(plan)}")


def _dry_run(plan: dict, root: Path, part: int | None) -> None:
    results = run_mod.load_results(root, plan)
    for number in [part] if part else [p["part"] for p in plan["parts"]]:
        for name, engine, jobs in run_mod.left_to_run(plan, results, number):
            print(f"{name}: {len(jobs)} jobs to run on {checks.NAMES[engine]}")
            for job in jobs:
                pair = job["pair"]
                seconds = round(plan_mod.job_seconds(pair))
                print(f"  {job['job_id']}: {pair['models'][engine]} | {pair['pack']} | {seconds} s")
    _print_parts(plan)
    print(f"digest {plan_mod.plan_digest(plan)}")


def _run(args: argparse.Namespace) -> None:
    plan = _load(args.root)
    digest = plan_mod.plan_digest(plan)
    if args.dry:
        _dry_run(plan, args.root, args.part)
        return
    if not args.run or args.plan_digest != digest or not args.forge_profile or args.part is None:
        raise plan_mod.PlanRefused(
            f"run needs --run, --part, --forge-profile and the approved --plan-digest {digest}"
        )
    run_mod.require_output_folder(plan, args.root)
    profile = json.loads(args.forge_profile.read_text(encoding="utf-8"))
    engines = run_mod.PackEngines(plan, args.root, profile)
    run_mod.run_part(plan, args.root, engines, args.part)


def _collect(args: argparse.Namespace) -> None:
    plan = _load(args.root)
    found = checks.collect(plan, run_mod.load_results(args.root, plan))
    if not args.dry:
        atomic_write_json(args.root / "checks.json", found, indent=1)
    print("\n".join(checks.in_words(found)))


def _key_file(args: argparse.Namespace, part: int) -> Path:
    return args.key_dir / f"key-part{part}.json"


def _set_folder(args: argparse.Namespace, part: int) -> Path:
    return args.root / "sittings" / f"part{part}"


def _sitting(args: argparse.Namespace) -> None:
    if args.key_dir is None or args.part is None:
        raise plan_mod.PlanRefused("sitting needs --part and --key-dir")
    plan = _load(args.root)
    results = run_mod.load_results(args.root, plan)
    checked = checks.collect(plan, results)
    if args.dry:
        members = plan_mod.part_of(plan, args.part)["pairs"]
        good = sum(
            pair["ok"] and not pair.get("no_embedding") and pair["pair"] in members
            for pair in checked["pairs"]
        )
        if args.pairs is not None:
            good = max(0, min(good, args.pairs))
        print(f"dry: would build sets of {sitting.set_sizes(good)} pairs")
        return
    made = sitting.build_sets(
        plan,
        results,
        checked,
        args.part,
        _set_folder(args, args.part),
        _key_file(args, args.part),
        args.pairs,
    )
    print(json.dumps(made, indent=1))


def _verdict(args: argparse.Namespace) -> None:
    if args.key_dir is None:
        raise plan_mod.PlanRefused("verdict needs --key-dir")
    plan = _load(args.root)
    checked = checks.collect(plan, run_mod.load_results(args.root, plan))
    answers = []
    not_rated: set[str] = set()
    for part in plan["parts"]:
        key_file = _key_file(args, part["part"])
        if key_file.is_file():
            answers += sitting.read_answers(plan, _set_folder(args, part["part"]), key_file)
            not_rated |= sitting.not_chosen(key_file)
    found = verdict_mod.verdict(plan, checked, answers, frozenset(not_rated))
    if not args.dry:
        atomic_write_json(args.root / "verdict.json", found, indent=1)
    print("\n".join(verdict_mod.in_words(found)))


COMMANDS = {
    "plan": _plan,
    "run": _run,
    "collect": _collect,
    "sitting": _sitting,
    "verdict": _verdict,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _outside(args.root, args.key_dir)
        COMMANDS[args.command](args)
        return EXIT_OK
    except (plan_mod.PlanRefused, SittingRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    except run_mod.RunStopped as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return EXIT_STOPPED


if __name__ == "__main__":
    raise SystemExit(main())
