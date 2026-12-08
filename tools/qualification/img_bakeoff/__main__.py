"""IMG-BAKEOFF-H commands (design ``docs/work_packages/IMG-BAKEOFF_cross_family_image_comparison.md`` sections 5, 6 and 12).

    python -m tools.qualification.img_bakeoff --dry-run [--prompt-set P] [--chunk C] [--plan-digest D] [plan options]
    python -m tools.qualification.img_bakeoff --dry-run --retry-missing --chunk C [--prompt-set P]
    python -m tools.qualification.img_bakeoff --run --plan-digest D --chunk C [--max-minutes M] [--job-timeout-minutes N]
    python -m tools.qualification.img_bakeoff --run --retry-missing --plan-digest D --chunk C [--max-minutes M]
    python -m tools.qualification.img_bakeoff --release-unknown --plan-digest D
    python -m tools.qualification.img_bakeoff --build-sittings --run-dir DIR [--seed-index N] [--prompts S01,N02] [--per-sitting 10]
    python -m tools.qualification.img_bakeoff --analyze --run-dir DIR

Plan options (they change the digest): ``--flux-second dev|schnell``, ``--zimage-second bf16|juggernautz`` (the OD-B1 fallbacks),
``--no-ideogram-quality`` (OD-B6's second Ideogram arm), ``--quality-prompts``, ``--preflight-prompts``, ``--no-probes``.

``--dry-run`` prints the plan, its digest, the hours and the chunk table, then compiles every job (or the named chunks') offline
through the product path (NJR freeze, caption verification, refusal checks). No GPU, no app, no backend: it only reads the
private prompt set, the model files (their SHA-256 is remembered under the bakeoff folder) and the application's own tables.
``--run`` refuses unless ``--plan-digest`` is this plan's digest, so a run happens only after the owner's explicit go in the
session that names the digest and the chunks. It refuses while StableNew (port 47631) or a foreign ComfyUI/Forge is up, compiles
the chunk before the first runtime starts, never closes, kills or restarts anything, and checks ``--max-minutes`` only between
jobs. ``--retry-missing`` runs again only the jobs that failed, into a new folder, with the same digest.

Exit codes: 0 ok, 1 refused (digest, plan, prompt set, unknown chunk, a run folder of another plan), 2 stopped (device loss, a
job past the timeout, three failures in a row), 3 refused at the guards (the app or a Forge/Comfy is up), 4 a job does not compile
to the plan, 5 the chunk finished with jobs not done (failed, unknown, pending, or the time limit).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from tools.qualification.img_bakeoff import analyze as analyze_mod
from tools.qualification.img_bakeoff import blind as blind_mod
from tools.qualification.img_bakeoff import plan as plan_mod
from tools.qualification.img_bakeoff import run as run_mod
from tools.qualification.img_bakeoff import state as state_mod
from tools.qualification.img_bakeoff.run import (
    EXIT_COMPILE,
    EXIT_GUARD,
    EXIT_INCOMPLETE,
    EXIT_OK,
    EXIT_REFUSED,
    EXIT_STOPPED,
)

__all__ = [
    "EXIT_COMPILE",
    "EXIT_GUARD",
    "EXIT_INCOMPLETE",
    "EXIT_OK",
    "EXIT_REFUSED",
    "EXIT_STOPPED",
    "main",
]


def _ids(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group()
    for flag in ("dry-run", "run", "release-unknown", "build-sittings", "analyze"):
        mode.add_argument(f"--{flag}", action="store_true")
    parser.add_argument(
        "--retry-missing",
        action="store_true",
        help="run again only the jobs that failed (alone, or with --dry-run)",
    )
    parser.add_argument("--prompt-set", default=str(plan_mod.DEFAULT_PROMPT_SET))
    parser.add_argument(
        "--root", default=str(plan_mod.ROOT), help="where run-<digest12> folders are written"
    )
    parser.add_argument("--plan-digest", default="")
    parser.add_argument(
        "--chunk", default="", help="comma list of chunk ids, for example A1 or B1a,B1b"
    )
    parser.add_argument(
        "--max-minutes",
        type=float,
        default=0.0,
        help="stop between jobs after this long (0 = no limit)",
    )
    parser.add_argument(
        "--job-timeout-minutes", type=float, default=run_mod.JOB_TIMEOUT_SECONDS / 60
    )
    parser.add_argument("--flux-second", default="dev", choices=sorted(plan_mod.FLUX_SECOND))
    parser.add_argument("--zimage-second", default="bf16", choices=sorted(plan_mod.ZIMAGE_SECOND))
    parser.add_argument("--no-ideogram-quality", action="store_true")
    parser.add_argument(
        "--quality-prompts",
        default="",
        help="comma list of prompt ids (default: every second one per class)",
    )
    parser.add_argument(
        "--preflight-prompts",
        default="",
        help="comma list of prompt ids (default: the first SFW and NSFW)",
    )
    parser.add_argument(
        "--no-probes",
        action="store_true",
        help="leave the fallback checkpoints out of the pre-flight",
    )
    parser.add_argument(
        "--skip-file-hash",
        action="store_true",
        help="dry-run only: do not hash the model files (the digest is then not a run digest)",
    )
    parser.add_argument(
        "--run-dir", default="", help="a run folder (for --build-sittings and --analyze)"
    )
    parser.add_argument("--seed-index", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--prompts", default="", help="--build-sittings: only these prompt ids")
    parser.add_argument("--per-sitting", type=int, default=10)
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument(
        "--no-context",
        action="store_true",
        help="--build-sittings: leave the 'What was asked' text out",
    )
    return parser


class Inputs:
    """Everything a command reads from the machine, injectable so tests need no files, GPU or app."""

    def __init__(
        self,
        *,
        environment: plan_mod.Environment | None = None,
        guards: run_mod.Guards | None = None,
        prepare: Callable[[], list[str]] | None = None,
        freezer: Callable[[run_mod.BakeoffJob, Path], Any] | None = None,
        executor_factory: Callable[[Path, float], Any] | None = None,
        clip_loader: Callable[[], Any] | None = None,
    ) -> None:
        self.environment = environment
        self.guards = guards
        self.prepare = prepare or run_mod.prepare_environment
        self.freezer = freezer or run_mod.freeze
        self.executor_factory = executor_factory or run_mod.RealExecutor
        self.clip_loader = clip_loader


def _plan(args: argparse.Namespace, inputs: Inputs) -> plan_mod.Plan:
    prompt_set = plan_mod.load_prompt_set(Path(args.prompt_set))
    environment = inputs.environment
    if environment is None and args.skip_file_hash:
        environment = plan_mod.Environment(
            file_identity=lambda c: {"name": c.file, "bytes": 0, "sha256": "not-hashed"}
        )
    return plan_mod.build_plan(
        prompt_set,
        flux_second=args.flux_second,
        zimage_second=args.zimage_second,
        ideogram_quality=not args.no_ideogram_quality,
        quality_prompts=_ids(args.quality_prompts),
        preflight_prompts=_ids(args.preflight_prompts),
        probes=not args.no_probes,
        environment=environment,
    )


def _load(args: argparse.Namespace, inputs: Inputs) -> plan_mod.Plan | None:
    try:
        return _plan(args, inputs)
    except (plan_mod.PromptSetError, plan_mod.PlanError) as exc:
        print("STOP: the plan cannot be built:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return None


def _print_compile(report: run_mod.CompileReport, count: int) -> None:
    print(
        f"\ncompiled offline: {len(report.rows)} of {count} jobs; intent digest {report.digest[:12]}"
    )
    for line in report.refused[:30]:
        print(f"  REFUSED {line}")
    for line in report.problems[:30]:
        print(f"  PROBLEM {line}")
    if len(report.refused) + len(report.problems) > 60:
        print("  ... more not shown")


def dry_run(args: argparse.Namespace, inputs: Inputs) -> int:
    plan = _load(args, inputs)
    if plan is None:
        return EXIT_REFUSED
    print("\n".join(plan_mod.describe(plan)))
    note = "  (file hashes skipped: NOT a run digest)" if args.skip_file_hash else ""
    print(f"\nplan digest {plan.digest}{note}")
    if args.plan_digest:
        print(
            f"--plan-digest {'matches' if args.plan_digest == plan.digest else 'DOES NOT MATCH'} this plan"
        )
    run_dir = plan_mod.run_folder(plan, Path(args.root))
    print(f"run folder: {run_dir}")
    try:
        chunks = run_mod.chunk_selection(plan, args.chunk) if args.chunk else plan.chunk_ids()
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    jobs = plan.jobs_of(chunks)
    if args.retry_missing:
        state = state_mod.StateFile(run_dir / "state.jsonl")
        latest = state.latest()
        jobs = [
            j for j in jobs if latest.get(plan.job_key(j), {}).get("status") == state_mod.FAILED
        ]
        print(f"\nretry subset: {len(jobs)} failed job(s) in {', '.join(chunks)}")
        for unknown in state.unknown():
            print(
                f"  state unknown (left running): {unknown.get('checkpoint')} / {unknown.get('prompt')} / seed {unknown.get('seed_index')}"
            )
    try:
        notes = inputs.prepare()
    except Exception as exc:  # noqa: BLE001 - an unreadable install is reported; the compile then says what it cannot do
        notes = [f"environment could not be prepared: {type(exc).__name__}: {str(exc)[:160]}"]
    for line in notes:
        print(f"note: {line}")
    report = run_mod.compile_jobs(
        plan, jobs, output_dir=run_dir / "compile", freezer=inputs.freezer
    )
    _print_compile(report, len(jobs))
    return EXIT_OK if report.ok else EXIT_COMPILE


def run_command(args: argparse.Namespace, inputs: Inputs) -> int:
    plan = _load(args, inputs)
    if plan is None:
        return EXIT_REFUSED
    if args.skip_file_hash:
        print(
            "STOP: --skip-file-hash is for --dry-run only; a run needs the file hashes in its digest."
        )
        return EXIT_REFUSED
    print(f"plan digest {plan.digest}")
    if args.plan_digest != plan.digest:
        print(
            f"STOP: --plan-digest {args.plan_digest!r} is not the digest of this plan; nothing was run."
        )
        return EXIT_REFUSED
    try:
        chunks = run_mod.chunk_selection(plan, args.chunk)
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    jobs = plan.jobs_of(chunks)
    missing = sorted({j.checkpoint for j in jobs if plan.files.get(j.checkpoint) is None})
    if missing:
        print(f"STOP: the model file of {', '.join(missing)} was not found; nothing was run.")
        return EXIT_REFUSED
    try:
        (inputs.guards or run_mod.Guards()).check()
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_GUARD
    run_dir = plan_mod.run_folder(plan, Path(args.root))
    for line in inputs.prepare():
        print(f"note: {line}")
    report = run_mod.compile_jobs(
        plan, jobs, output_dir=run_dir / "compile", freezer=inputs.freezer
    )
    _print_compile(report, len(jobs))
    if not report.ok:
        print("STOP: a job does not compile to the plan; nothing was run.")
        return EXIT_COMPILE
    tag = "-".join(chunks) + ("-retry" if args.retry_missing else "")
    folder = run_mod.next_run_folder(run_dir, tag)
    try:
        run_mod.write_plan_record(plan, run_dir)
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    folder.mkdir(parents=True, exist_ok=True)
    executor = inputs.executor_factory(folder, args.job_timeout_minutes * 60)
    try:
        result = run_mod.run_chunks(
            plan,
            chunks,
            run_dir=run_dir,
            executor=getattr(executor, "execute", executor),
            retry=args.retry_missing,
            max_minutes=args.max_minutes,
            on_backend_change=getattr(executor, "on_backend_change", None),
            folder=folder,
        )
    finally:
        close = getattr(executor, "close", None)
        for error in (close() if callable(close) else []) or []:
            print(f"teardown: {error}")
    for message in result.messages:
        print(message)
    print(f"states in {', '.join(chunks)}: {result.counts}")
    print(f"run folder: {run_dir}")
    return result.code


def release_unknown(args: argparse.Namespace, inputs: Inputs) -> int:
    plan = _load(args, inputs)
    if plan is None:
        return EXIT_REFUSED
    if args.plan_digest != plan.digest:
        print(
            f"STOP: --plan-digest {args.plan_digest!r} is not the digest of this plan; nothing was changed."
        )
        return EXIT_REFUSED
    state = state_mod.StateFile(plan_mod.run_folder(plan, Path(args.root)) / "state.jsonl")
    released = state.release_unknown(
        "owner decision: the job's state was unknown after a stop; it may be retried"
    )
    print(f"{len(released)} job(s) left running are now failed, so --retry-missing may run them.")
    return EXIT_OK


def build_sittings_command(args: argparse.Namespace) -> int:
    if not args.run_dir:
        print("STOP: --build-sittings needs --run-dir")
        return EXIT_REFUSED
    try:
        prompt_set = plan_mod.load_prompt_set(Path(args.prompt_set))
        built = blind_mod.build_sittings(
            Path(args.run_dir),
            prompt_set,
            seed_index=args.seed_index,
            prompt_ids=_ids(args.prompts),
            per_sitting=args.per_sitting,
            with_context=not args.no_context,
            allow_incomplete=args.allow_incomplete,
        )
    except (plan_mod.PromptSetError, blind_mod.SittingRefused, OSError) as exc:
        print(f"STOP: {type(exc).__name__}: {getattr(exc, 'problems', exc)}")
        return EXIT_REFUSED
    for sitting in built.sittings:
        print(
            f"built {sitting.sitting_id}: {sitting.screens} screens ({sitting.content}) in {sitting.folder}"
        )
    for prompt, seed_index, why in built.skipped:
        print(f"not built: {prompt} seed {seed_index}: {why}")
    return EXIT_OK if built.sittings else EXIT_INCOMPLETE


def analyze_command(args: argparse.Namespace, inputs: Inputs) -> int:
    if not args.run_dir:
        print("STOP: --analyze needs --run-dir")
        return EXIT_REFUSED
    try:
        found = analyze_mod.analyze(Path(args.run_dir), clip_loader=inputs.clip_loader)
    except (analyze_mod.AnalysisRefused, blind_mod.SittingRefused, OSError) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    print(analyze_mod.summary_text(Path(args.run_dir)))
    print(
        f"wrote speed_summary.csv ({found['checkpoints']} checkpoints) and metrics.csv ({found['pictures']} pictures)"
    )
    print(
        f"wrote report.md: {found['screens']} rated seed-1 screens, {found['variety']} variety cells "
        f"(CLIP: {found['clip']}), {found['unresolved']} unresolved pairs"
    )
    return EXIT_OK


def main(argv: Sequence[str] | None = None, *, inputs: Inputs | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    others = [args.release_unknown, args.build_sittings, args.analyze]
    runs = args.run or (args.retry_missing and not args.dry_run)
    if not (args.dry_run or runs or any(others)):
        parser.error(
            "one of --dry-run, --run, --retry-missing, --release-unknown, --build-sittings, --analyze is required"
        )
    if args.retry_missing and any(others):
        parser.error("--retry-missing goes alone, with --run, or with --dry-run")
    if runs and not args.chunk:
        parser.error("a run needs --chunk (one chunk per go)")
    inputs = inputs or Inputs()
    if args.dry_run:
        return dry_run(args, inputs)
    if args.release_unknown:
        return release_unknown(args, inputs)
    if args.build_sittings:
        return build_sittings_command(args)
    if args.analyze:
        return analyze_command(args, inputs)
    return run_command(args, inputs)


if __name__ == "__main__":
    sys.exit(main())
