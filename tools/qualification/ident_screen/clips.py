"""IDENT-SCREEN stage V-A commands: 12 A14B clips through the app's idle batch inbox (design section 4).

    python -m tools.qualification.ident_screen.clips --dry-run [--plan-digest D]
    python -m tools.qualification.ident_screen.clips --to-inbox --plan-digest D --source-root ROOT [--owner-plan]
    python -m tools.qualification.ident_screen.clips --collect --jobs-db DB
    python -m tools.qualification.ident_screen.clips --build-sittings [--register]
    python -m tools.qualification.ident_screen.clips --verdict

``--dry-run`` checks the 12 pinned first frames and the references, and writes the batch as a preview under
``<workdir>/inbox_preview`` after the app's own validator accepts it. It writes nothing to the live inbox and uses no GPU.
``--to-inbox`` refuses a wrong digest before it looks for any file, then copies the start pictures under ``--source-root``
(a folder the app allows for batch sources: ``batch_inbox_source_roots``, by default its output folder) and writes the batch
to the app's inbox; without ``--owner-plan`` an experimental warning waits for the owner's tap. ``--collect`` reads the jobs
back by id from a snapshot of ``--jobs-db``; ``--build-sittings`` builds the blind sitting; ``--verdict`` reads the answers
(the rule is a proposal awaiting the owner).

Exit codes: 0 ok, 1 refused, 5 the answers are incomplete.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tools.acceptance import inbox_batch
from tools.qualification.ident_screen import clips_inbox as inbox_mod
from tools.qualification.ident_screen import clips_plan as plan_mod
from tools.qualification.ident_screen import clips_rating as rating_mod

HOME = Path.home()
DEFAULT_WORKDIR = HOME / "qual" / "identscreen" / "clips"
DEFAULT_RUN_DIR = HOME / "qual" / "identscreen" / "run"
DEFAULT_SCREEN = HOME / "qual" / "char_lib_cls1" / "run"
EXIT_OK, EXIT_REFUSED, EXIT_INCOMPLETE = 0, 1, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.ident_screen.clips",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = p.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "to-inbox", "collect", "build-sittings", "verdict"):
        mode.add_argument(f"--{flag}", action="store_true")
    p.add_argument("--plan", default=str(plan_mod.PLAN_FILE))
    p.add_argument("--plan-digest", default="")
    p.add_argument("--workdir", default=str(DEFAULT_WORKDIR))
    p.add_argument("--run-dir", default=str(DEFAULT_RUN_DIR), help="the stage I run (read only)")
    p.add_argument(
        "--screen-dir", default=str(DEFAULT_SCREEN), help="the CL-S1 screen run (read only)"
    )
    p.add_argument(
        "--source-root",
        default="",
        help="for --to-inbox: a folder the app takes batch sources from",
    )
    p.add_argument("--inbox-root", default="")
    p.add_argument("--jobs-db", default="")
    p.add_argument("--owner-plan", action="store_true")
    p.add_argument("--register", action="store_true")
    p.add_argument("--rating-folder", default="")
    return p


def _stop(message: str) -> int:
    print(f"STOP: {message}")
    return EXIT_REFUSED


def describe(plan: dict[str, Any]) -> list[str]:
    low, high = plan_mod.estimate_minutes(plan)
    clips = plan_mod.clips_of(plan)
    return [
        f"IDENT-SCREEN stage V-A: {len(plan['characters'])} characters x {len(plan['cases'])} cases x "
        f"{len(plan['sources'])} frame sources ({', '.join(plan['sources'])}) = {len(clips)} clips",
        f"plan digest:        {plan_mod.plan_digest(plan)}",
        f"base (stage I):     {plan['base']['digest']}",
        f"workflow:           {plan['workflow']}@{plan['version']}, {plan['frames']} frames at {plan['fps']} fps",
        f"estimated GPU time: {low} to {high} min",
        f"reading rule:       {plan['reading']['status']}: {plan['reading']['pick']} end-Yes at least "
        f"{plan['reading']['end_yes_min']} of {plan['reading']['of']} and not below {plan['reading']['other']}",
    ]


def _evidence(args: argparse.Namespace, plan: dict[str, Any]) -> plan_mod.Evidence | None:
    try:
        return plan_mod.load_evidence(plan, Path(args.run_dir), Path(args.screen_dir))
    except plan_mod.SourceRefused as exc:
        print("STOP: the pinned pictures are not as the plan names them:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return None


def dry_run(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest and args.plan_digest != digest:
        return _stop(f"--plan-digest {args.plan_digest} is not this plan's digest {digest}")
    print("\n".join(describe(plan)))
    evidence = _evidence(args, plan)
    if evidence is None:
        return EXIT_REFUSED
    print(
        f"pictures:           {len(evidence.frames)} first frames and {len(evidence.references)} references match their SHA-256"
    )
    work = Path(args.workdir)
    preview = work / "inbox_preview"
    if preview.exists():
        shutil.rmtree(preview)
    clips = plan_mod.clips_of(plan)
    pictures = plan_mod.stage_pictures(clips, evidence, preview / "pictures")
    batch = inbox_mod.build_batch(
        plan, [inbox_mod.intent_for(plan, clip, pictures[clip.key]) for clip in clips]
    )
    target, checked = inbox_batch.write_batch(
        batch, source_roots=[str(preview)], inbox_root=preview
    )
    print(
        f"batch:              {len(clips)} jobs, {checked.batch_id} passes the app's validator -> {target}"
    )
    print(
        f"Nothing was written to the live inbox or the rating folder; the preview is under {preview}"
    )
    return EXIT_OK


def to_inbox(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest != digest:
        return _stop(
            f"--plan-digest {args.plan_digest or '(missing)'} is not this plan's digest {digest}"
        )
    if not args.source_root:
        return _stop(
            "--to-inbox needs --source-root: a folder the app takes batch sources from "
            "(batch_inbox_source_roots; by default the app's output folder)"
        )
    evidence = _evidence(args, plan)
    if evidence is None:
        return EXIT_REFUSED
    root = Path(args.source_root)
    clips = plan_mod.clips_of(plan)
    try:
        pictures = plan_mod.stage_pictures(clips, evidence, root / f"_ident_clips_{digest[:12]}")
        target, record = inbox_mod.write_clips(
            plan,
            clips,
            pictures,
            work=Path(args.workdir),
            inbox_root=Path(args.inbox_root) if args.inbox_root else None,
            source_roots=[str(root)],
            owner_plan=args.owner_plan,
        )
    except (inbox_mod.HandoverRefused, ValueError, OSError) as exc:
        return _stop(f"{type(exc).__name__}: {exc}")
    print(f"{len(clips)} jobs, batch {record['batch_id']} written to {target}")
    print(
        "The app plans it at its next scan"
        + ("" if args.owner_plan else "; any warning waits for the owner's tap")
    )
    return EXIT_OK


def collect(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    if not args.jobs_db:
        return _stop("--collect needs --jobs-db")
    work = Path(args.workdir)
    try:
        reader = inbox_mod.RepositoryReader(Path(args.jobs_db), work, "clips")
        try:
            result = inbox_mod.collect(plan, work=work, reader=reader)
        finally:
            reader.close()
    except (inbox_mod.HandoverRefused, OSError, KeyError, ValueError) as exc:
        return _stop(f"{type(exc).__name__}: {exc}")
    bad = {key: item for key, item in result["jobs"].items() if not item["ok"]}
    print(
        f"{len(result['jobs'])} jobs read back, {len(result['jobs']) - len(bad)} fine, {len(bad)} failed"
    )
    for key, item in bad.items():
        print(f"  failed {key}: {'; '.join(item['problems'])}")
    return EXIT_OK


def _register(args: argparse.Namespace, spec: Path) -> None:
    from src.app.review_gateway_ratings import default_rating_folder

    folder = Path(args.rating_folder or default_rating_folder())
    print(f"registered: {rating_mod.register(spec, folder)}")


def build_sittings(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    work = Path(args.workdir)
    spec = work / "sitting" / "rating_set.json"
    try:
        if args.register and spec.is_file():
            # already built (a sitting is never rebuilt over its answers): only put it on the phone's To rate tab
            _register(args, spec)
            return EXIT_OK
        records = inbox_mod.load_records(work)
        evidence = _evidence(args, plan)
        if evidence is None:
            return EXIT_REFUSED
        built = rating_mod.build_sitting(plan, records, evidence, work)
        print(f"built {built['task_id']}: {built['items']} items ({built['spec']})")
        for key in built["left_out"]:
            print(f"  left out (failed): {key}")
        if args.register:
            _register(args, spec)
    except (
        inbox_mod.HandoverRefused,
        rating_mod.SittingRefused,
        ValueError,
        KeyError,
        OSError,
    ) as exc:
        return _stop(f"{type(exc).__name__}: {exc}")
    return EXIT_OK


def verdict(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    try:
        reading = rating_mod.read_answers(
            plan,
            rating_mod.answers_of(Path(args.workdir)),
            rating_mod.first_frame_answers(Path(args.run_dir)),
        )
    except (rating_mod.SittingRefused, ValueError, KeyError, OSError) as exc:
        return _stop(f"{type(exc).__name__}: {exc}")
    for source, t in reading.tallies.items():
        print(
            f"{source}: answered {t.answered}; end Yes/Partly/No {t.end['yes']}/{t.end['partly']}/{t.end['no']}; "
            f"throughout {t.throughout['yes']}/{t.throughout['partly']}/{t.throughout['no']}; keep {t.keep_yes}; "
            f"drift {t.drift} (first-frame Yes {t.first_yes} minus end Yes {t.end['yes']})"
        )
    print(f"reading ({plan['reading']['status']}): {reading.outcome}: {reading.reason}")
    return EXIT_INCOMPLETE if reading.outcome == "incomplete" else EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args(argv)
    plan = plan_mod.load_plan(Path(args.plan))
    if args.dry_run:
        return dry_run(args, plan)
    if args.to_inbox:
        return to_inbox(args, plan)
    if args.collect:
        return collect(args, plan)
    if args.build_sittings:
        return build_sittings(args, plan)
    return verdict(args, plan)


if __name__ == "__main__":
    sys.exit(main())
