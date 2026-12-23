"""CHAIN-3 commands (a qualification screen, not product work).

    python -m tools.qualification.chain3_character_lora check                 # people, files, models, graphs, time (no GPU)
    python -m tools.qualification.chain3_character_lora plan                  # the run digest, every job and prompt
    python -m tools.qualification.chain3_character_lora run --canary --plan-digest D   # warm-up and one pair, compared
    python -m tools.qualification.chain3_character_lora run --plan-digest D   # everything; can be started again
    python -m tools.qualification.chain3_character_lora summary               # jobs made, times, differences (no judgement)
    python -m tools.qualification.chain3_character_lora sitting [--register]  # the blind phone sitting
    python -m tools.qualification.chain3_character_lora read                  # opens the key; only when every answer is in

Exit codes: 0 ok, 1 refused, 2 the run stopped, 4 the canary's LoRA changed nothing, 5 finished with a clip missing.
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
from tools.qualification.chain3_character_lora import plan as plan_mod
from tools.qualification.chain3_character_lora import run as run_mod
from tools.qualification.chain3_character_lora import sittings as sittings_mod
from tools.qualification.cont5_identity import run as cont5

HOME = Path.home()
DEFAULT_ROOT = HOME / "qual" / "chain3"
DEFAULT_JOBS_DB = HOME / "projects" / "StableNew-main" / "state" / "jobs.sqlite3"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_NO_CHANGE, EXIT_INCOMPLETE = 0, 1, 2, 4, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.chain3_character_lora",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("command", choices=("plan", "check", "run", "sitting", "read", "summary"))
    p.add_argument("--plan", default=str(plan_mod.PLAN_FILE))
    p.add_argument("--root", default=str(DEFAULT_ROOT), help="the run folder")
    p.add_argument("--people", default="", help="the private people file (people.json in the root)")
    p.add_argument("--jobs-db", default=str(DEFAULT_JOBS_DB))
    p.add_argument("--plan-digest", default="")
    p.add_argument("--canary", action="store_true", help="run only the warm-up and one pair")
    p.add_argument("--register", action="store_true")
    p.add_argument(
        "--accept-missing", action="store_true", help="build the sitting though clips are missing"
    )
    return p


def _report_people(plan: dict, people: list[dict]) -> None:
    print(f"people: {len(people)} of {plan['people']}")
    for person in people:
        if person["loras"]:
            used = ", ".join(f"{h}-noise at {v['strength']}" for h, v in person["loras"].items())
            print(f"  {person['id']}: both arms, LoRA {used}")
        else:
            print(f"  {person['id']}: today arm only (no LoRA file)")
    with_lora = sum(1 for p in people if p["loras"])
    for arm, count in ((plan_mod.TODAY, len(people)), (plan_mod.LORA, with_lora)):
        if count < int(plan["verdict"]["min_people"]):
            print(f"NOTE: the {arm} arm has {count} people, too few for a verdict")
    arms = [job.method for job in run_mod.clips_of(plan, people)]
    minutes = plan_mod.expected_seconds(plan, arms) / 60
    print(f"clips: {len(arms)} counted and one warm-up, about {minutes:.0f} minutes of GPU time")


def _ready(
    plan: dict, people: list[dict], layout: cont5.Layout
) -> tuple[run_mod.Study, cont5.Runtime]:
    """Everything that can be checked without a GPU."""

    layout.root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(layout.root).free / 1024**3
    if free < float(plan["run"]["min_free_gb"]):
        raise cont5.Refused(f"only {free:.0f} GB free at {layout.root}")
    print(f"disk: {free:.0f} GB free")
    study = run_mod.Study(plan, people, layout)
    moved = run_mod.moved_on(plan)
    if moved and not cont5.load_results(layout, study.digest)["rows"]:
        raise cont5.Refused(moved)
    print(f"NOTE: {moved}; this run goes on as it began" if moved else "graph: today's Continue")
    models_root = layout.root / "models"
    pins = run_mod.stage_loras(people, models_root)
    runtime = cont5.Runtime(layout, models_root, port=int(plan["run"]["port"]))
    wanted = {**plan["models"], **pins}
    found = files_mod.check_models(
        {"models": wanted}, runtime.prepare(), cache_file=layout.hash_cache
    )
    for label in found:
        print(f"model: {wanted[label]['filename']} {wanted[label]['sha256']}")
    study.prepare()
    for job in run_mod.steps_of(plan, people):
        study.build(study.view, job)
    print(f"graphs: all {len(study.view['cases'])} build")
    print(f"launch: {' '.join(runtime.command(plan['launch']))}")
    return study, runtime


def cmd_plan(plan: dict, people: list[dict]) -> int:
    print(f"plan digest {plan_mod.run_digest(plan, people)}")
    _report_people(plan, people)
    prompts = {case["case"]: case for case in plan_mod.view(plan, people)["cases"]}
    for job in run_mod.steps_of(plan, people):
        case = prompts[job.case]
        width, height = case["size"]
        print(f"{job.step_id} ({width}x{height}, seed {case['seed']}): {case['prompt']}")
    for rule in plan["verdict"]["rules"]:
        print(f"- {rule}")
    return EXIT_OK


def cmd_check(plan: dict, people: list[dict], layout: cont5.Layout) -> int:
    for person in people:
        for field in ("start_picture", "original_picture"):
            print(f"{person['id']} {field}: {person[field]['sha256']}")
    _ready(plan, people, layout)
    _report_people(plan, people)
    print(f"check passed; plan digest {plan_mod.run_digest(plan, people)}")
    return EXIT_OK


def cmd_run(plan: dict, people: list[dict], args: argparse.Namespace, layout: cont5.Layout) -> int:
    digest = plan_mod.run_digest(plan, people)
    if args.plan_digest != digest:
        raise cont5.Refused(f"--plan-digest must be {digest}")
    canary = run_mod.canary_person(plan, people)
    results = cont5.load_results(layout, digest)
    run_mod.verify_chain(plan, people, results)
    if args.canary and canary is None:
        raise cont5.Refused("nobody has a LoRA file, so there is no pair to compare")
    if canary and not args.canary:
        pair = run_mod.pair_difference(plan, layout, results, canary)
        if pair is None:
            raise cont5.Refused("run --canary first: it compares one pair before the rest is made")
        if not pair["changes_the_clip"]:
            raise cont5.Refused(f"the canary's LoRA changed nothing: {pair}")
    study, runtime = _ready(plan, people, layout)
    jobs_db = Path(args.jobs_db)
    try:
        results = cont5.run_study(
            study.view,
            layout,
            runtime,
            parents={},
            steps=run_mod.steps_of(plan, people, canary=args.canary),
            before_step=study.before_step,
            build=study.build,
            names=run_mod.names,
            collect=study.collect,
            digest=digest,
            queue_count=lambda: active_jobs(jobs_db),
            log=lambda line: print(line, flush=True),
        )
    except cont5.RunStopped as exc:
        print(f"STOPPED: {exc}")
        return EXIT_STOPPED
    if args.canary:
        pair = run_mod.pair_difference(plan, layout, results, str(canary))
        if pair is None:
            print("the canary pair is not complete")
            return EXIT_INCOMPLETE
        print(json.dumps(pair, indent=1))
        if not pair["changes_the_clip"]:
            print(f"THE LORA CHANGES NOTHING: under {plan['canary']['min_percent']}%; do not go on")
            return EXIT_NO_CHANGE
        return EXIT_OK
    missing = run_mod.summary(plan, people, layout)["missing"]
    print(f"finished; clips missing: {missing or 'none'}")
    return EXIT_INCOMPLETE if missing else EXIT_OK


def cmd_sitting(
    plan: dict, people: list[dict], args: argparse.Namespace, layout: cont5.Layout
) -> int:
    results = cont5.load_results(layout, plan_mod.run_digest(plan, people))
    run_mod.verify_chain(plan, people, results)
    sitting_dir = layout.root / "sitting_a"
    if not sitting_dir.exists():
        missing = run_mod.summary(plan, people, layout)["missing"]
        if missing and not args.accept_missing:
            raise cont5.Refused(f"clips are missing (--accept-missing builds without): {missing}")
        built = sittings_mod.build(plan, people, layout, results)
        print(f"{built['items']} items, {built['clips']} clips")
    problems = sittings_mod.leak_problems(sitting_dir, people)
    for problem in problems:
        print(f"LEAK: {problem}")
    if problems:
        return EXIT_REFUSED
    if args.register:
        from src.app.review_gateway_ratings import default_rating_folder

        spec = sitting_dir / "rating_set.json"
        print(f"registered {sittings_mod.register(spec, default_rating_folder())}")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    plan = plan_mod.load_plan(Path(args.plan))
    layout = cont5.Layout(Path(args.root))
    try:
        people = plan_mod.load_people(Path(args.people or layout.root / "people.json"), plan)
        if args.command == "plan":
            return cmd_plan(plan, people)
        if args.command == "check":
            return cmd_check(plan, people, layout)
        if args.command == "run":
            return cmd_run(plan, people, args, layout)
        if args.command == "sitting":
            return cmd_sitting(plan, people, args, layout)
        cont5.load_results(layout, plan_mod.run_digest(plan, people))
        if args.command == "read":
            found = sittings_mod.verdict(plan, sittings_mod.read_part(layout, plan, "a"))
        else:
            found = run_mod.summary(plan, people, layout)
        print(json.dumps(found, indent=1))
        return EXIT_OK
    except plan_mod.SourceRefused as exc:
        for problem in exc.problems:
            print(f"REFUSED: {problem}")
    except (cont5.Refused, sittings_mod.SittingRefused) as exc:
        print(f"REFUSED: {exc}")
    return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
