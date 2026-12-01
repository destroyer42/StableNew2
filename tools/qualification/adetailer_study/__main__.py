"""Operator commands of the ADS-1 face pilot. Work happens in ``--root``, outside the repository.

    python -m tools.qualification.adetailer_study init --root DIR --checkpoint NAME
    python -m tools.qualification.adetailer_study select --root DIR --records learning_records.jsonl [--dry]
    python -m tools.qualification.adetailer_study base --root DIR --batch 1 [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.adetailer_study classify --root DIR
    python -m tools.qualification.adetailer_study stage-a --root DIR [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.adetailer_study verdicts --root DIR --stage a
    python -m tools.qualification.adetailer_study stage-b --root DIR [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.adetailer_study verdicts --root DIR --stage b
    python -m tools.qualification.adetailer_study report --root DIR

``base``, ``stage-a`` and ``stage-b`` use the GPU. Without ``--approved-plan-sha256`` they compile, check and print
the plan digest and start nothing. With the matching digest they start managed Forge (close the app first), run the
phase and stop it. Each run needs the owner's authorization of that exact plan.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json, atomic_write_text
from src.utils.checkpoint_identity import checkpoint_key
from tools.qualification.adetailer_study import analysis, run, selection, sittings
from tools.qualification.adetailer_study.jobs import (
    Arm,
    compile_arm,
    compile_base,
    plan_digest,
    verify_arms,
)
from tools.qualification.adetailer_study.study import Study, init_study, read_json


def _output(study: Study, phase: str) -> Path:
    return run.phase_dir(study, phase) / "output"


def build_phase(
    study: Study, command: str, batch: int = 1
) -> tuple[str, list[Any], list[dict], dict]:
    """``(phase, records, job descriptions, extra plan facts)`` of a GPU phase, compiled and checked."""

    if command == "base":
        phase = f"base-{batch}"
        records = compile_base(study, batch, _output(study, phase))
        jobs = [
            {"job_id": r.job_id, "prompt": r.positive_prompt, "negative": r.negative_prompt}
            for r in records
        ]
        return phase, records, jobs, {}
    sources = {s["source_id"]: s for s in study.sources}
    extra: dict[str, Any] = {}
    references: list[Any] = []
    if command == "stage-a":
        phase = "a"
        chosen = analysis.stage_a_sources(study)
        arms = analysis.stage_a_arms(chosen)
        extra["severity"] = {
            s["source_id"]: severity for severity, found in chosen.items() for s in found
        }
    else:
        phase = "b"
        arms = analysis.stage_b_arms(study)
        # Check Stage B against the Stage A arm it extends: only the step count may differ.
        wanted = {(a.source_id, a.denoise) for a in arms}
        ran = read_json(run.phase_dir(study, "a") / "plan.json")["jobs"]
        references = [
            (
                reference,
                compile_arm(study, sources[reference.source_id], reference, _output(study, "a")),
            )
            for reference in (Arm(**{k: v for k, v in job.items() if k != "job_id"}) for job in ran)
            if reference.role == "grid" and (reference.source_id, reference.denoise) in wanted
        ]
    if not arms:
        raise ValueError("there is nothing to run: no source or strength qualifies")
    records = [
        compile_arm(study, sources[arm.source_id], arm, _output(study, phase)) for arm in arms
    ]
    verify_arms([*references, *zip(arms, records, strict=True)])
    return phase, records, [arm.to_dict() for arm in arms], extra


def add_base_sources(study: Study, phase: str, rows: list[dict[str, Any]]) -> int:
    return sum(
        study.add_source(
            Path(row["path"]),
            origin="base",
            prompt=row["prompt"],
            negative=row["negative"],
            source_stage="txt2img",
        )
        for row in rows
        if row["status"] == "completed" and row.get("path")
    )


def _preflight(stack: Any, checkpoint: str) -> None:
    """Refuse before any job when the companion extension or the checkpoint is not there."""

    from src.pipeline.adetailer_localized import COMPANION_EXTENSION
    from src.utils import managed_forge_runtime as managed

    extension = (
        managed.managed_install_dir(managed.load_manifest())
        / "data"
        / "extensions"
        / COMPANION_EXTENSION
    )
    if not extension.is_dir():
        raise RuntimeError(
            f"{COMPANION_EXTENSION} is not installed (bootstrap with -SyncOwnedExtensions)"
        )
    titles = [str(m.get("model_name") or m.get("title") or "") for m in stack.client.get_models()]
    if checkpoint_key(checkpoint) not in {checkpoint_key(title) for title in titles}:
        raise RuntimeError(f"the checkpoint {checkpoint!r} is not listed by Forge")


def execute(
    study: Study, phase: str, records: list[Any], jobs: list[dict], extra: dict
) -> list[dict[str, Any]]:
    """Start managed Forge, run the phase, stop Forge. Resource peaks are recorded, never a stop rule."""

    from tools.acceptance.img_forge_120_default_acceptance import (
        DefaultManagedRuntime,
        build_default_stack,
    )
    from tools.qualification.vid110.monitor import ResourceSampler

    runtime = DefaultManagedRuntime()  # refuses a configuration that is not managed Forge
    checkpoint = study.settings["checkpoint"]

    def stack_factory(state_dir: Path, output_dir: Path) -> Any:
        stack = build_default_stack(state_dir, output_dir)
        _preflight(stack, checkpoint)
        return stack

    try:
        runtime.start()  # holds the application lock, so the app must be closed
        return run.run_phase(
            study,
            phase,
            records,
            jobs,
            stack_factory=stack_factory,
            extra_plan=extra,
            sampler=ResourceSampler(log_path=run.phase_dir(study, phase) / "telemetry.csv"),
        )
    finally:
        runtime.stop()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="adetailer_study",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    names = ("init", "select", "base", "classify", "stage-a", "verdicts", "stage-b", "report")
    subs = {name: commands.add_parser(name) for name in names}
    for sub in subs.values():
        sub.add_argument("--root", type=Path, required=True)
    subs["init"].add_argument("--checkpoint", required=True)
    for name, kind in (
        ("vae", str),
        ("sampler", str),
        ("scheduler", str),
        ("cfg-scale", float),
        ("clip-skip", int),
        ("base-steps", int),
        ("width", int),
        ("height", int),
    ):
        subs["init"].add_argument(f"--{name}", type=kind)
    subs["select"].add_argument("--records", type=Path, required=True)
    subs["select"].add_argument("--dry", action="store_true", help="print counts and copy nothing")
    subs["base"].add_argument("--batch", type=int, choices=(1, 2), default=1)
    for name in ("base", "stage-a", "stage-b"):
        subs[name].add_argument("--approved-plan-sha256", default="")
    for name in ("classify", "verdicts"):
        subs[name].add_argument("--rating-folder", type=Path, help="default: this PC's")
    subs["verdicts"].add_argument("--stage", choices=("a", "b"), required=True)
    return parser


def _rating_folder(args: argparse.Namespace) -> Path:
    from src.app.review_gateway_ratings import default_rating_folder

    return args.rating_folder or default_rating_folder()


def main(argv: list[str] | None = None, *, executor: Callable[..., list] = execute) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            recipe = {
                name: getattr(args, name)
                for name in (
                    "vae",
                    "sampler",
                    "scheduler",
                    "cfg_scale",
                    "clip_skip",
                    "base_steps",
                    "width",
                    "height",
                )
            }
            print(json.dumps(init_study(args.root, checkpoint=args.checkpoint, **recipe).settings))
            return 0
        study = Study(args.root.resolve())
        _ = study.settings  # a folder that is not a study is refused before anything else
        if args.command == "select":
            counts = selection.select_owner_pictures(study, args.records, dry=args.dry)
            print(json.dumps(counts, sort_keys=True))
        elif args.command == "classify":
            print(json.dumps(sittings.register_classification(study, _rating_folder(args))))
        elif args.command == "verdicts":
            outputs = analysis.outputs_to_judge(study, args.stage)
            print(
                json.dumps(
                    sittings.register_verdicts(study, args.stage, outputs, _rating_folder(args))
                )
            )
        elif args.command == "report":
            report = analysis.build_report(study)
            atomic_write_json(study.root / "report.json", report, indent=1)
            text = analysis.report_text(report)
            atomic_write_text(study.root / "report.md", text)
            print(text)
        else:
            phase, records, jobs, extra = build_phase(
                study, args.command, getattr(args, "batch", 1)
            )
            digest = plan_digest(records)
            if not args.approved_plan_sha256:
                facts = {"dry": True, "phase": phase, "jobs": len(records), "plan_sha256": digest}
                if (
                    "severity" in extra
                ):  # fewer than six of either means: consider another base batch first
                    facts["sources"] = dict(Counter(extra["severity"].values()))
                print(json.dumps(facts))
                return 0
            if args.approved_plan_sha256 != digest:
                raise PermissionError(
                    f"the plan is now {digest}; the approved digest does not match"
                )
            rows = executor(study, phase, records, jobs, extra)
            if args.command == "base":
                add_base_sources(study, phase, rows)
            failed = sum(row["status"] != "completed" for row in rows)
            print(json.dumps({"phase": phase, "jobs": len(rows), "not_completed": failed}))
            return 1 if failed else 0
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(f"adetailer_study: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
