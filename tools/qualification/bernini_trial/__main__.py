"""BERNINI-TRIAL commands (a trial, not product work).

    python -m tools.qualification.bernini_trial plan                          # the plan, its digest, every graph digest, the prompts
    python -m tools.qualification.bernini_trial check                         # the CONT-3 inputs and the model files against the plan
    python -m tools.qualification.bernini_trial run --plan-digest D --smoke   # the one short smoke clip
    python -m tools.qualification.bernini_trial run --plan-digest D [--limit N]
    python -m tools.qualification.bernini_trial sitting [--register]          # the blind phone sitting from the finished clips
    python -m tools.qualification.bernini_trial read                          # opens the keys; only when every answer is in
    python -m tools.qualification.bernini_trial sitting --repeat [--register] # round 2: repairs and drifted clips only
    python -m tools.qualification.bernini_trial read --repeat                 # round 2 repairs, round 1 new clips
    python -m tools.qualification.bernini_trial summary                       # times and memory per clip (no judgement)

``run`` refuses unless ``--plan-digest`` is the digest of the frozen ``plan.json``, and refuses a changed input or model file.
It checks the app's job queue before every clip and runs on a ComfyUI it starts itself (port 8188); anything already listening
there is left alone. Exit codes: 0 ok, 1 refused, 2 the run stopped, 5 finished with a clip not completed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from tools.qualification.bernini_trial import files as files_mod
from tools.qualification.bernini_trial import graphs as graphs_mod
from tools.qualification.bernini_trial import plan as plan_mod
from tools.qualification.bernini_trial import run as run_mod
from tools.qualification.bernini_trial import sittings as sittings_mod

HOME = Path.home()
DEFAULT_ROOT = HOME / "qual" / "bernini"
DEFAULT_CONT3 = HOME / "qual" / "cont3" / "run"
DEFAULT_JOBS_DB = HOME / "projects" / "StableNew-main" / "state" / "jobs.sqlite3"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_INCOMPLETE = 0, 1, 2, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.bernini_trial", description=__doc__
    )
    p.add_argument("command", choices=("plan", "check", "run", "sitting", "read", "summary"))
    p.add_argument("--plan", default=str(plan_mod.PLAN_FILE))
    p.add_argument("--root", default=str(DEFAULT_ROOT), help="the trial folder (models/ and run/)")
    p.add_argument("--cont3-run", default=str(DEFAULT_CONT3))
    p.add_argument("--jobs-db", default=str(DEFAULT_JOBS_DB))
    p.add_argument("--plan-digest", default="")
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--register", action="store_true")
    p.add_argument("--repeat", action="store_true", help="round 2 of the sitting (see README.md)")
    return p


def _layout(args: argparse.Namespace) -> run_mod.Layout:
    return run_mod.Layout(Path(args.root) / "run")


def cmd_plan(plan: dict) -> int:
    print(f"plan digest {plan_mod.plan_digest(plan)}")
    for clip in [plan_mod.smoke_clip(plan), *plan_mod.clips_of(plan)]:
        graph = graphs_mod.build_graph(plan, clip)
        print(
            f"{clip.clip_id}: seed {clip.seed}, {clip.frames} frames, graph {graphs_mod.graph_digest(graph)[:16]}"
        )
        print(f"    {plan_mod.prompt_for(plan, clip)}")
    return EXIT_OK


def cmd_check(plan: dict, args: argparse.Namespace) -> int:
    layout = _layout(args)
    problems: list[str] = []
    try:
        plan_mod.check_inputs(plan, Path(args.cont3_run))
        print("CONT-3 inputs: all 8 files match the plan")
    except plan_mod.SourceRefused as exc:
        problems += exc.problems
    runtime = run_mod.TrialRuntime(layout, Path(args.root) / "models")
    try:
        folders = runtime.prepare()
        found = files_mod.check_models(plan, folders, cache_file=layout.hash_cache)
        for key, path in found.items():
            print(f"model {key}: {path}")
    except plan_mod.SourceRefused as exc:
        problems += exc.problems
    except run_mod.TrialRefused as exc:
        problems.append(str(exc))
    for problem in problems:
        print(f"REFUSED: {problem}")
    return EXIT_REFUSED if problems else EXIT_OK


def cmd_run(plan: dict, args: argparse.Namespace) -> int:
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest != digest:
        print(f"REFUSED: --plan-digest must be {digest}")
        return EXIT_REFUSED
    layout = _layout(args)
    jobs_db = Path(args.jobs_db)
    runtime = run_mod.TrialRuntime(layout, Path(args.root) / "models")
    try:
        folders = runtime.prepare()
        files_mod.check_models(plan, folders, cache_file=layout.hash_cache)
        run_mod.prepare_inputs(plan, layout, Path(args.cont3_run))
        results = run_mod.load_results(layout, digest)
        submitted = run_mod.load_submitted(layout)
        if args.smoke:
            clips = [plan_mod.smoke_clip(plan)]
            if run_mod.finished(results, clips[0].clip_id):
                print("the smoke clip is already done")
                return EXIT_OK
        else:
            clips = run_mod.pending(plan, results, submitted)
            if args.limit:
                clips = clips[: args.limit]
        results = run_mod.run_trial(
            plan, layout, runtime, clips=clips, queue_count=lambda: run_mod.active_jobs(jobs_db)
        )
    except (plan_mod.SourceRefused, run_mod.TrialRefused) as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    except run_mod.RunStopped as exc:
        print(f"STOPPED: {exc}")
        return EXIT_STOPPED
    bad = [r["clip_id"] for r in results["rows"] if r["status"] != "completed"]
    return EXIT_INCOMPLETE if bad else EXIT_OK


def _sitting_dirs(args: argparse.Namespace, repeat: bool) -> tuple[Path, Path]:
    """The sitting folder and the folder of its singles key."""

    root, suffix = _layout(args).root, "-round-2" if repeat else ""
    return root / f"sitting{suffix}", root / f"keys{suffix}"


def cmd_sitting(plan: dict, args: argparse.Namespace) -> int:
    layout = _layout(args)
    results = run_mod.load_results(layout, plan_mod.plan_digest(plan))
    root, keys = _sitting_dirs(args, args.repeat)
    try:
        pairs = sittings_mod.build_pairs(plan, layout, results, root, repeat=args.repeat)
        singles = sittings_mod.build_singles(plan, layout, results, root, keys, repeat=args.repeat)
        problems = sittings_mod.leak_problems(root)
    except sittings_mod.SittingRefused as exc:
        print(f"REFUSED: {exc}")
        return EXIT_REFUSED
    print(f"pairs: {pairs['pairs']} ({pairs['skipped']} skipped); singles: {singles['items']}")
    if problems:
        for problem in problems:
            print(f"LEAK: {problem}")
        return EXIT_REFUSED
    if args.register:
        from src.app.review_gateway_ratings import default_rating_folder

        folder = default_rating_folder()
        for built in (pairs, singles):
            print(f"registered {sittings_mod.register(Path(built['spec']), folder)}")
    return EXIT_OK


def _tallies(plan: dict, args: argparse.Namespace, repeat: bool) -> dict:
    root, keys = _sitting_dirs(args, repeat)
    task = plan["sitting"]["singles"]["task_id"] + (sittings_mod.REPEAT if repeat else "")
    return sittings_mod.read_answers(
        root / "pairs",
        root / "singles" / "answers" / f"{task}.json",
        keys / "singles_key.json",
    )


def cmd_read(plan: dict, args: argparse.Namespace) -> int:
    tallies = _tallies(plan, args, False)
    if args.repeat:
        tallies = sittings_mod.repeat_tallies(tallies, _tallies(plan, args, True))
    print(json.dumps(sittings_mod.reading_verdict(plan, tallies), indent=1))
    return EXIT_OK


def cmd_summary(plan: dict, args: argparse.Namespace) -> int:
    results = run_mod.load_results(_layout(args), plan_mod.plan_digest(plan))
    for row in results["rows"]:
        peaks = row["peaks"]
        print(
            f"{row['clip_id']:28} {row['status']:10} {'warm' if row['warm'] else 'cold'} "
            f"{row['wall_seconds']} s  vram {peaks['vram_used_mib']} MiB  "
            f"free RAM low {peaks['ram_available_min_gb']} GB  seed {row['seed']}  graph {row['graph_digest'][:12]}"
        )
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    plan = plan_mod.load_plan(Path(args.plan))
    handlers = {
        "plan": lambda: cmd_plan(plan),
        "check": lambda: cmd_check(plan, args),
        "run": lambda: cmd_run(plan, args),
        "sitting": lambda: cmd_sitting(plan, args),
        "read": lambda: cmd_read(plan, args),
        "summary": lambda: cmd_summary(plan, args),
    }
    return handlers[args.command]()


if __name__ == "__main__":
    sys.exit(main())
