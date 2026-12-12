"""CONT-4 "Finish on the original picture" check (work package ``docs/work_packages/CONT-4_continue_returns_to_original_picture.md``).

    python -m tools.qualification.cont4_anchor --dry-run [--plan-digest D] [--evidence DIR] [--workdir DIR]
    python -m tools.qualification.cont4_anchor --to-inbox phase1|phase2 --plan-digest D --workdir DIR
        [--inbox-root DIR] [--source-root DIR]... [--owner-plan] [--evidence DIR]
    python -m tools.qualification.cont4_anchor --collect phase1|phase2 --workdir DIR --jobs-db FILE
    python -m tools.qualification.cont4_anchor --build-sittings --workdir DIR [--register] [--rating-folder DIR]
    python -m tools.qualification.cont4_anchor --verdict --workdir DIR

``--dry-run`` prints the plan digest, the 40 jobs and the estimated GPU time; checks the CONT-3 pictures, hand-off frames
and lead frames by SHA-256 (a missing or changed one refuses); and writes both batches, checked by the app's own batch
validator, under ``<workdir>/inbox_preview`` (never the live inbox). It uses no GPU, runtime or network.

``--to-inbox phase1`` hands over hop 1 and reach; ``--collect phase1`` reads them back and picks each arm's own hand-off
frames; ``--to-inbox phase2`` hands over hop 2 from those (refused before phase 1 is collected); ``--collect phase2``;
``--build-sittings`` makes the three blind sittings (``--register`` puts them on the phone's To rate tab); ``--verdict``
reads the owner's answers. Exit codes: 0 ok, 1 refused (digest, pictures, an order of steps, missing answers).
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any

from tools.qualification.cont4_anchor import inbox as inbox_mod
from tools.qualification.cont4_anchor import plan as plan_mod
from tools.qualification.cont4_anchor import sittings, verdict

HOME = Path.home()
DEFAULT_EVIDENCE = HOME / "qual" / "cont3" / "run"
DEFAULT_WORKDIR = HOME / "qual" / "cont4" / "run"
DEFAULT_DRY_WORKDIR = HOME / "qual" / "cont4" / "dry"
EXIT_REFUSED = 1


def describe(plan: dict[str, Any], jobs: list[plan_mod.Job]) -> list[str]:
    low, high = plan_mod.ESTIMATE_MINUTES
    by_stage = plan_mod.counts(jobs)
    lines = [
        f"CONT-4 screen plan: {len(plan['cases'])} pictures, {len(jobs)} jobs "
        f"({by_stage['hop1']} hop 1, {by_stage['hop2']} hop 2, {by_stage['reach']} reach)",
        f"plan digest:          {plan_mod.plan_digest(plan)}",
        f"estimated GPU time:   {low} to {high} min (about {low / 60:.1f} to {high / 60:.1f} h, with the engine reloads)",
    ]
    for phase in plan_mod.PHASES:
        part = plan_mod.phase_jobs(jobs, phase)
        part_low, part_high = plan_mod.estimate_for(jobs, part)
        lines.append(
            f"  {phase}: {len(part)} jobs ({', '.join(f'{n} {s}' for s, n in plan_mod.counts(part).items())}), "
            f"{part_low} to {part_high} min"
        )
    return lines


def _setup(
    args: argparse.Namespace,
) -> tuple[dict[str, Any], list[plan_mod.Job], dict[str, plan_mod.Evidence]] | None:
    plan = plan_mod.load_plan()
    base = plan_mod.load_base_plan(plan)
    jobs = plan_mod.build_jobs(plan, base)
    try:
        evidence = plan_mod.load_evidence(plan, base, Path(args.evidence or DEFAULT_EVIDENCE))
    except plan_mod.SourceRefused as exc:
        print("\n".join(describe(plan, jobs)))
        print("STOP: the CONT-3 evidence is not as the plan names it:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return None
    return plan, jobs, evidence


def dry_run(args: argparse.Namespace) -> int:
    plan = plan_mod.load_plan()
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest and args.plan_digest != digest:
        print(f"STOP: --plan-digest {args.plan_digest} is not this plan's digest {digest}")
        return EXIT_REFUSED
    work = Path(args.workdir or DEFAULT_DRY_WORKDIR)
    state = _setup(args)
    if state is None:
        return EXIT_REFUSED
    plan, jobs, evidence = state
    print("\n".join(describe(plan, jobs)))
    if args.plan_digest:
        print("--plan-digest matches this plan")
    print(
        f"pictures: {len(evidence)} crops, hand-off frames and lead-frame sets resolved by SHA-256 "
        f"({args.evidence or DEFAULT_EVIDENCE})"
    )
    preview = work / "inbox_preview"
    if preview.exists():
        shutil.rmtree(preview)
    pictures = plan_mod.stage_pictures(jobs, evidence, work / "pictures")
    handoffs = inbox_mod.stand_in_handoffs(evidence)
    phase2, _skipped = inbox_mod.phase2_jobs(jobs, handoffs)
    batches = {
        "phase1": (
            plan_mod.phase_jobs(jobs, "phase1"),
            inbox_mod.phase1_intents(plan_mod.phase_jobs(jobs, "phase1"), pictures),
        ),
        "phase2": (phase2, inbox_mod.phase2_intents(phase2, handoffs, pictures, work / "pictures")),
    }
    for phase, (part, intents) in batches.items():
        batch = inbox_mod.build_batch(plan, phase, intents)
        from tools.acceptance import inbox_batch

        target, checked = inbox_batch.write_batch(
            batch, source_roots=[str(work)], inbox_root=preview / phase
        )
        stand_in = " (stand-in hand-off frames)" if phase == "phase2" else ""
        print(
            f"{phase}: {len(part)} jobs{stand_in}, batch {checked.batch_id} passes the app's batch validation "
            f"-> {target}"
        )
    print(
        f"Nothing was written to the live inbox or the rating folder; the preview is under {preview}"
    )
    return 0


def to_inbox(args: argparse.Namespace) -> int:
    plan = plan_mod.load_plan()
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest != digest:
        print(
            f"STOP: --plan-digest {args.plan_digest or '(missing)'} is not this plan's digest {digest}"
        )
        return EXIT_REFUSED
    if not args.workdir:
        print("STOP: --to-inbox needs --workdir (under a root the app allows for batch sources)")
        return EXIT_REFUSED
    work = Path(args.workdir)
    state = _setup(args)
    if state is None:
        return EXIT_REFUSED
    plan, jobs, evidence = state
    phase = args.to_inbox
    try:
        pictures = plan_mod.stage_pictures(jobs, evidence, work / "pictures")
        if phase == "phase1":
            part = plan_mod.phase_jobs(jobs, "phase1")
            intents = inbox_mod.phase1_intents(part, pictures)
        else:
            records = inbox_mod.load_records(work, "phase1")
            part, skipped = inbox_mod.phase2_jobs(jobs, records["handoffs"])
            for key, why in skipped.items():
                print(f"skipped {key}: {why}")
            if not part:
                print("STOP: no hop 2 job can start (no hop 1 clip left a hand-off frame)")
                return EXIT_REFUSED
            intents = inbox_mod.phase2_intents(
                part, records["handoffs"], pictures, work / "pictures"
            )
        target, entry = inbox_mod.write_phase(
            plan,
            phase,
            part,
            intents,
            work=work,
            inbox_root=Path(args.inbox_root) if args.inbox_root else None,
            source_roots=args.source_root,
            owner_plan=args.owner_plan,
        )
    except (
        inbox_mod.PhaseRefused,
        plan_mod.SourceRefused,
        ValueError,
        FileExistsError,
        OSError,
    ) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    print(f"{phase}: {len(part)} jobs, batch {entry['batch_id']} written to {target}")
    print(
        "The app plans it at its next scan"
        + ("" if args.owner_plan else '; it waits for the owner\'s tap on the "needs your OK" card')
    )
    return 0


def collect(args: argparse.Namespace) -> int:
    if not (args.workdir and args.jobs_db):
        print("STOP: --collect needs --workdir and --jobs-db")
        return EXIT_REFUSED
    work, phase = Path(args.workdir), args.collect
    plan = plan_mod.load_plan()
    try:
        reader = inbox_mod.RepositoryReader(Path(args.jobs_db), work, phase)
        try:
            result = inbox_mod.collect_phase(plan, phase, work=work, reader=reader)
        finally:
            reader.close()
    except (inbox_mod.PhaseRefused, OSError, KeyError) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    bad = {key: item for key, item in result["jobs"].items() if not item["ok"]}
    print(
        f"{phase}: {len(result['jobs'])} jobs read back, {len(result['jobs']) - len(bad)} fine, {len(bad)} failed"
    )
    for key, item in bad.items():
        print(f"  failed {key}: {'; '.join(item['problems'])}")
    for key, why in result.get("excluded", {}).items():
        print(f"  no hand-off frame for {key}: {why}")
    peaks = [item["peaks"] for item in result["jobs"].values() if item.get("peaks")]
    print(
        f"resource peaks recorded for {len(peaks)} job(s) (observation only) in {work / 'records' / (phase + '.json')}"
    )
    return 0


def _load_records(work: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    return inbox_mod.load_records(work, "phase1"), inbox_mod.load_records(work, "phase2")


def _register(args: argparse.Namespace, work: Path) -> None:
    folder = Path(args.rating_folder) if args.rating_folder else None
    for path in sittings.register_all(work, folder):
        print("registered:", path)


def build_sittings(args: argparse.Namespace) -> int:
    work = Path(args.workdir)
    if args.register and (work / "sittings").is_dir():
        # already built (a sitting is never rebuilt over its answers): only put them on the phone's To rate tab
        print(f"sittings already built under {work / 'sittings'}; registering them")
        _register(args, work)
        return 0
    state = _setup(args)
    if state is None:
        return EXIT_REFUSED
    plan, _jobs, evidence = state
    try:
        phase1, phase2 = _load_records(work)
        built = sittings.build_sittings(plan, evidence, phase1, phase2, work)
    except (
        inbox_mod.PhaseRefused,
        sittings.SittingRefused,
        FileExistsError,
        ValueError,
        KeyError,
        OSError,
    ) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    print(
        f"{built['pairs']['count']} complete pair(s) of 8, {built['reach']['count']} reach pair(s) of 4, "
        f"{built['single'].get('items', 0)} single clip(s) of 16"
    )
    if args.register:
        _register(args, work)
    else:
        print(
            "register with: python -m tools.qualification.cont4_anchor --build-sittings --register --workdir ..."
        )
    return 0


def print_verdict(args: argparse.Namespace) -> int:
    root = Path(args.workdir) / "sittings"
    try:
        pairs = verdict.tally_pairs(
            root / "pairs" / "pairwise.csv", root / "pairs" / "pairwise_key.json"
        )
        answers = root / "single" / "answers" / f"{sittings.SINGLE_TASK}.json"
        singles = verdict.tally_singles(answers, root / "single" / "same_person_key.json")
        have, wanted = (
            verdict.single_answer_count(answers),
            verdict.single_item_count(root / "single" / "same_person_key.json"),
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"STOP: the sittings are not rated yet or unreadable: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    if not any(pairs.wins[q] or pairs.same[q] for q in pairs.wins):
        print("STOP: no pair has been answered yet")
        return EXIT_REFUSED
    if have < wanted:
        print(f"STOP: the single-clip sitting has {have} of {wanted} clips answered")
        return EXIT_REFUSED
    result = verdict.check_verdict(pairs, singles)
    for name, (holds, miss) in result.lines.items():
        print(f"  {name}: {'holds' if holds else f'misses by {miss}'}")
    print(f"B against A: {result.outcome}" + "".join(f"; {reason}" for reason in result.reasons))
    try:
        reach = verdict.tally_reach(
            root / "reach" / "pairwise.csv", root / "reach" / "pairwise_key.json"
        )
    except (OSError, ValueError, KeyError):
        reach = None
    if reach is not None:
        print("Reach, described only (never part of the verdict):")
        for question, tally in reach.items():
            print(f"  {question}: B {tally['b']}, A {tally['a']}, same {tally['same']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "build-sittings", "verdict"):
        mode.add_argument(f"--{flag}", action="store_true")
    mode.add_argument("--to-inbox", choices=plan_mod.PHASES, default="")
    mode.add_argument("--collect", choices=plan_mod.PHASES, default="")
    parser.add_argument("--evidence", default="", help="the CONT-3 run folder (read only)")
    parser.add_argument("--inbox-root", default="")
    parser.add_argument("--source-root", action="append", default=[])
    parser.add_argument("--jobs-db", default="")
    parser.add_argument("--plan-digest", default="")
    parser.add_argument("--workdir", default="")
    parser.add_argument(
        "--owner-plan",
        action="store_true",
        help="carry the digest as the owner's plan (after approval)",
    )
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--rating-folder", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if args.dry_run:
        return dry_run(args)
    if args.to_inbox:
        return to_inbox(args)
    if args.collect:
        return collect(args)
    if not args.workdir:
        print("STOP: this needs --workdir")
        return EXIT_REFUSED
    return build_sittings(args) if args.build_sittings else print_verdict(args)


if __name__ == "__main__":
    sys.exit(main())
