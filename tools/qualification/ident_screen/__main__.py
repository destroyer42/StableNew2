"""IDENT-SCREEN stage I commands (design ``docs/work_packages/IDENT-SCREEN_qwen_klein_identity_screen.md`` sections 3, 5 and 8).

    python -m tools.qualification.ident_screen --dry-run [--plan-digest D] [--arms Q1,Q2,K2] [--workdir DIR] [--check-files]
    python -m tools.qualification.ident_screen --run --plan-digest D [--arms Q1,Q2,K2] [--workdir DIR]
    python -m tools.qualification.ident_screen --report --workdir DIR
    python -m tools.qualification.ident_screen --build-sittings --workdir DIR [--register]
    python -m tools.qualification.ident_screen --verdict --workdir DIR

``--dry-run`` prints the plan and its digest, the estimated GPU time, the three reference pictures (found by SHA-256) and the four
pose maps (drawn and pinned), the model files each arm needs and whether the managed ComfyUI can see them (its
``extra_model_paths.yaml`` is only read), the graph digest of every job and, when the managed install is present, the check that
each graph's node classes exist in its source. It starts nothing, contacts nothing and uses no GPU. ``--check-files`` also
hashes the model files. An arm whose files are not visible is reported "not ready" and skipped by ``--run`` with the reason
recorded; the YAML is never edited here (OD-ID2, the one entry the owner approved, was made by hand).

``--run`` refuses unless ``--plan-digest`` is the digest of this plan, refuses while StableNew (port 47631) or a Forge or a
ComfyUI listens, and runs the ready arms on one ComfyUI the harness starts and stops itself. It never closes or kills anything
it did not start. ``--report`` writes the colour, scale, time and memory report; ``--build-sittings`` builds the one blind phone
sitting (the new pictures and A3 and A4 rated again); ``--verdict`` applies the pass rule to the answers.

Exit codes: 0 ok, 1 refused (digest, sources, an arm already submitted), 2 the run stopped, 3 refused at the guards, 5 finished
with pictures not completed or an arm skipped.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tools.qualification.char_lib_cls1 import plan as cls1_plan
from tools.qualification.char_lib_cls1 import poses as poses_mod
from tools.qualification.ident_screen import files as files_mod
from tools.qualification.ident_screen import graphs as graphs_mod
from tools.qualification.ident_screen import plan as plan_mod
from tools.qualification.ident_screen import report as report_mod
from tools.qualification.ident_screen import run as run_mod
from tools.qualification.ident_screen import sittings as sittings_mod
from tools.qualification.ident_screen import verdict as verdict_mod

HOME = Path.home()
DEFAULT_LABELS = HOME / "qual" / "source_labels" / "source_labels.json"
DEFAULT_WORKDIR = HOME / "qual" / "identscreen" / "run"
DEFAULT_SCREEN = HOME / "qual" / "char_lib_cls1" / "run"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_GUARD, EXIT_INCOMPLETE = 0, 1, 2, 3, 5


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m tools.qualification.ident_screen", description=__doc__
    )
    mode = p.add_mutually_exclusive_group(required=True)
    for flag in ("dry-run", "run", "report", "build-sittings", "verdict"):
        mode.add_argument(f"--{flag}", action="store_true")
    p.add_argument("--plan", default=str(plan_mod.PLAN_FILE))
    p.add_argument("--plan-digest", default="")
    p.add_argument("--arms", default="")
    p.add_argument("--workdir", default="")
    p.add_argument("--screen-dir", default=str(DEFAULT_SCREEN))
    p.add_argument("--label-file", default="")
    p.add_argument("--source-dir", action="append", default=[])
    p.add_argument("--check-files", action="store_true")
    p.add_argument("--register", action="store_true")
    return p


def _arms(args: argparse.Namespace, plan: dict[str, Any]) -> list[str]:
    wanted = [a.strip().upper() for a in args.arms.split(",") if a.strip()]
    unknown = [a for a in wanted if a not in plan["arms"]]
    if unknown:
        raise ValueError(
            f"unknown arm(s) {', '.join(unknown)}; the plan has {', '.join(plan_mod.arms_of(plan))}"
        )
    return [a for a in plan_mod.arms_of(plan) if not wanted or a in wanted]


def describe(plan: dict[str, Any]) -> list[str]:
    low, high = plan_mod.estimate_minutes(plan)
    return [
        f"IDENT-SCREEN stage I: {len(plan['characters'])} characters x {len(plan['cases'])} cases x "
        f"{len(plan_mod.arms_of(plan))} arms = {plan_mod.job_count(plan)} new pictures, arms {', '.join(plan_mod.arms_of(plan))}",
        f"plan digest:          {plan_mod.plan_digest(plan)}",
        f"base (CL-S1) digest:  {plan['base']['digest']}",
        f"estimated GPU time:   {low} to {high} min (about {low / 60:.1f} to {high / 60:.1f} h; app, Forge and any ComfyUI closed)",
        f"sitting:              {job_total(plan)} items ({plan_mod.job_count(plan)} new + "
        f"{len(plan['sitting']['rerated_baselines']) * len(plan_mod.cells_of(plan))} re-rated "
        f"{'/'.join(plan['sitting']['rerated_baselines'])})",
    ]


def job_total(plan: dict[str, Any]) -> int:
    return plan_mod.job_count(plan) + len(plan["sitting"]["rerated_baselines"]) * len(
        plan_mod.cells_of(plan)
    )


def managed_folders() -> tuple[dict[str, list[Path]], Path | None]:
    """The model folders the managed ComfyUI searches (its yaml read-only) and its source folder when installed."""

    from src.video.managed_comfy_runtime import detect_managed_comfy, load_managed_comfy_contract

    contract = load_managed_comfy_contract()
    detection = detect_managed_comfy(contract)
    source = detection.install_dir / "source"
    yaml_path = detection.runtime_dir / contract.extra_model_paths_file
    folders = files_mod.search_folders(
        yaml_path if yaml_path.is_file() else None, source if source.is_dir() else None
    )
    return folders, source if source.is_dir() else None


def _workspace(
    args: argparse.Namespace, plan: dict[str, Any], folder: Path
) -> run_mod.Workspace | None:
    try:
        return run_mod.prepare_workspace(
            plan,
            folder,
            label_file=Path(args.label_file) if args.label_file else DEFAULT_LABELS,
            search_dirs=[Path(d) for d in args.source_dir],
        )
    except cls1_plan.SourceRefused as exc:
        print("STOP: the reference pictures are not as the plan names them:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
    except poses_mod.PoseSpecError as exc:
        print(f"STOP: the pose maps do not pass: {exc}")
    return None


def dry_run(args: argparse.Namespace, plan: dict[str, Any], *, folders: Any = None) -> int:
    print("\n".join(describe(plan)))
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest:
        print(
            f"--plan-digest {'matches' if args.plan_digest == digest else 'DOES NOT MATCH'} this plan"
        )
    arms = _arms(args, plan)
    work = Path(args.workdir) if args.workdir else DEFAULT_WORKDIR.with_name("dry")
    workspace = _workspace(args, plan, work)
    if workspace is None:
        return EXIT_REFUSED
    print(
        f"references: {len(workspace.references)} resolved by SHA-256 ({work / 'identity_references'})"
    )
    print(f"pose maps:  {len(plan['poses'])} drawn and pinned ({work / 'poses'})")
    source = None
    if folders is None:
        folders, source = managed_folders()
    status = files_mod.check_plan(plan, folders, hash_files=args.check_files)
    node_ids: set[str] | None = None
    if source is not None:
        from tools.qualification.img_backend_qual_100.comfy_graphs import scan_source_node_ids

        node_ids = scan_source_node_ids(source)
    problems = 0
    for arm in arms:
        spec = plan["arms"][arm]
        files = status[arm]
        print(
            f"\n== arm {arm} ({spec['family']}, images: {', '.join(spec['images'])}) "
            f"{'READY' if files.ready else 'NOT READY (skipped by --run)'}"
        )
        for item in files.files:
            where = str(item.path) if item.path else "NOT VISIBLE to the managed ComfyUI"
            check = (
                "" if item.size_ok is None else (" size ok" if item.size_ok else " SIZE DIFFERS")
            )
            if item.sha256_ok is not None:
                check += " sha256 ok" if item.sha256_ok else " SHA-256 DIFFERS"
            print(f"  {item.role}/{item.filename}: {where}{check}")
        jobs = plan_mod.jobs_of(plan, arm)
        graph = graphs_mod.build_graph(plan, jobs[0])
        print(f"  first prompt: {plan_mod.prompt_for(plan, jobs[0])}")
        print(f"  first graph digest: {graphs_mod.graph_digest(graph)[:16]}")
        if node_ids is not None:
            missing = graphs_mod.classes_missing(graph, node_ids)
            print(
                "  node classes: "
                + ("all defined in the ComfyUI source" if not missing else "; ".join(missing))
            )
            problems += len(missing)
        else:
            print("  node classes: not checked (no managed ComfyUI source found)")
    ready = [a for a in arms if status[a].ready]
    print(f"\nready arms: {', '.join(ready) or 'none'}")
    if args.check_files is False:
        print("(sizes only; --check-files also hashes the model files)")
    return EXIT_OK if ready and not problems else EXIT_REFUSED


def run(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    digest = plan_mod.plan_digest(plan)
    if args.plan_digest != digest:
        print(
            f"STOP: --plan-digest must be {digest}; got {args.plan_digest or 'nothing'}. Nothing was started."
        )
        return EXIT_REFUSED
    arms = _arms(args, plan)
    work = Path(args.workdir) if args.workdir else DEFAULT_WORKDIR
    workspace = _workspace(args, plan, work)
    if workspace is None:
        return EXIT_REFUSED
    folders, _source = managed_folders()
    ready = files_mod.check_plan(plan, folders, hash_files=True)
    try:
        result = run_mod.run_stage(
            plan, workspace, arms, plan_sha=digest, ready=ready, guards=run_mod.Guards()
        )
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_GUARD
    for arm, reason in result.skipped.items():
        print(f"skipped {arm}: {reason}")
    for arm, reason in result.ended.items():
        print(f"ended {arm}: {reason}")
    if result.stopped:
        print(f"STOPPED: {result.stopped}")
        return EXIT_STOPPED
    return EXIT_OK if result.complete else EXIT_INCOMPLETE


def _references(plan: dict[str, Any], work: Path) -> dict[str, Path]:
    return {
        c["id"]: work / "identity_references" / cls1_plan.reference_name(c["id"])
        for c in plan["characters"]
    }


def report(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    work = Path(args.workdir) if args.workdir else DEFAULT_WORKDIR
    arms = [a for a in _arms(args, plan) if run_mod.Workspace(work, {}, work).arm_dir(a).is_dir()]
    built = report_mod.build_report(
        plan, work, Path(args.screen_dir), _references(plan, work), arms
    )
    json_path, md_path = report_mod.write_report(built, work)
    print(f"wrote {json_path} and {md_path}")
    return EXIT_OK


def _rating_folder() -> Path:
    """The folder the app and the phone sync read (not a folder of the harness's own)."""

    from src.app.review_gateway_ratings import default_rating_folder

    return Path(default_rating_folder())


def build_sittings(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    work = Path(args.workdir) if args.workdir else DEFAULT_WORKDIR
    out = work / "sittings"
    try:
        built = sittings_mod.build_sitting(
            plan, work, Path(args.screen_dir), out, references=_references(plan, work)
        )
    except sittings_mod.SittingRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    print(f"built {built['task_id']}: {built['items']} items ({built['spec']})")
    if args.register:
        print(f"registered: {sittings_mod.register(Path(built['spec']), _rating_folder())}")
    return EXIT_OK


def verdict(args: argparse.Namespace, plan: dict[str, Any]) -> int:
    work = Path(args.workdir) if args.workdir else DEFAULT_WORKDIR
    screen = Path(args.screen_dir)
    rows, waiting = sittings_mod.answered(work / "sittings")
    if waiting:
        print(f"waiting for the owner's answers: {', '.join(waiting)}")
        return EXIT_INCOMPLETE
    skipped = {}
    record = work / "screen.json"
    if record.is_file():
        import json

        skipped = json.loads(record.read_text(encoding="utf-8")).get("skipped") or {}
    arms = [a for a in plan_mod.arms_of(plan) if a not in skipped]
    baselines = list(plan["sitting"]["rerated_baselines"])
    rule = plan["pass_rule"]
    measured = verdict_mod.measures(plan, work, screen, [*arms, str(rule["at_least_baseline"])])
    result = verdict_mod.stage_verdict(
        verdict_mod.tally(rows),
        measured,
        rule,
        arms=arms,
        baseline_arms=baselines,
        per_arm=verdict_mod.per_arm_count(plan),
        skipped=skipped,
    )
    print(f"outcome: {result.outcome}" + (f" ({result.pick})" if result.pick else ""))
    for arm, lines in result.lines.items():
        print(
            f"{arm}: "
            + "; ".join(f"{name} {'ok' if ok else 'SHORT'}" for name, (ok, _miss) in lines.items())
        )
    for reason in result.reasons:
        print(f"- {reason}")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    plan = plan_mod.load_plan(Path(args.plan))
    if args.dry_run:
        return dry_run(args, plan)
    if args.run:
        return run(args, plan)
    if args.report:
        return report(args, plan)
    if args.build_sittings:
        return build_sittings(args, plan)
    return verdict(args, plan)


if __name__ == "__main__":
    sys.exit(main())
