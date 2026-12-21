"""CNET-POSE-QUAL commands (design ``docs/work_packages/CNET-POSE-QUAL_openpose.md``).

    python -m tools.qualification.cnet_pose --root DIR --library [--output-root DIR] [--no-images]
    python -m tools.qualification.cnet_pose --root DIR --plan
    python -m tools.qualification.cnet_pose --root DIR --submit --approved-plan-sha256 D [--held]
    python -m tools.qualification.cnet_pose --root DIR --collect [--jobs-db PATH]
    python -m tools.qualification.cnet_pose --root DIR --score
    python -m tools.qualification.cnet_pose --root DIR --build-sitting [--register] [--rating-folder DIR]
    python -m tools.qualification.cnet_pose --root DIR --verdict

``--library`` builds the pose maps in the app's OpenPose library (CPU only). ``--plan`` finds the installed SDXL OpenPose
ControlNet models, compiles every job offline through the product path and prints the one digest ``--submit`` must be given.
``--submit`` runs the jobs once on a managed Forge it starts itself (app closed, or ``--held`` under ``queue_control hold``).
``--collect`` reads the finished run back, ``--score`` re-detects each pose, ``--build-sitting`` builds the blind sittings and
``--verdict`` unblinds them into the result table.

Exit codes: 0 ok, 1 refused, 2 stopped (device loss, a runtime that did not start), 3 refused at the guards, 4 a job does not
compile to the plan, 5 the run finished with pictures not completed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.cnet_pose import collect as collect_mod
from tools.qualification.cnet_pose import compile as compile_mod
from tools.qualification.cnet_pose import library as library_mod
from tools.qualification.cnet_pose import plan as plan_mod
from tools.qualification.cnet_pose import run as run_mod
from tools.qualification.cnet_pose import sittings, verdict

DEFAULT_ROOT = Path.home() / "qual" / "cnet-pose"
DEFAULT_OUTPUT_ROOT = Path("C:/Users/rob/projects/StableNew-main/output")
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_GUARD, EXIT_COMPILE, EXIT_INCOMPLETE = 0, 1, 2, 3, 4, 5


def _registry() -> Any:
    from src.assets import AssetRegistry

    return AssetRegistry()


def _library_root(registry: Any) -> Path:
    from src.conditioning.openpose_library import library_root

    root = library_root(getattr(registry, "webui_root", None))
    if root is None:
        raise FileNotFoundError("no WebUI root is configured; there is no OpenPose library")
    return root


def installed_models(registry: Any | None = None) -> list[str]:
    """Installed SDXL OpenPose ControlNet models, by the same rules the app's admission uses."""

    from src.assets.controlnet_identity import MODEL_MODALITIES
    from src.assets.controlnet_structure import STATUS_SDXL, list_controlnet_models, name_key
    from src.conditioning.openpose_catalog import controlnet_folder

    folder = controlnet_folder(registry or _registry())
    return [
        option.name
        for option in list_controlnet_models(folder)
        if option.evidence.status == STATUS_SDXL
        and MODEL_MODALITIES.get(name_key(option.name)) == plan_mod.MODALITY
    ]


def _plan_maps(entries: list[dict[str, Any]]) -> list[plan_mod.PoseMap]:
    return [
        plan_mod.PoseMap(
            e["map_id"],
            e["kind"],
            e["width"],
            e["height"],
            e["identity"],
            e["sha256"],
            e.get("detail", ""),
        )
        for e in library_mod.qual_maps(entries)
    ]


def library_command(args: argparse.Namespace, **injected: Any) -> int:
    registry = injected.get("registry") or _registry()
    root = _library_root(registry)
    entries = library_mod.build_drawn(root)
    print(f"drew {len(entries)} maps into {library_mod.library_folder(root)}")
    if not args.no_images:
        made = library_mod.build_from_images(
            root,
            Path(args.output_root),
            detector=injected.get("detector"),
            service=injected.get("service"),
        )
        entries += made
        print(
            f"made {len(made)} maps from output pictures (counts only; nothing about them is recorded)"
        )
    library_mod.mark_qual(entries)
    notes = [f"{p}" for p in library_mod.check_canvas(entries)]
    index = library_mod.write_index(root, entries, notes=notes)
    study = Path(args.root)
    study.mkdir(parents=True, exist_ok=True)
    atomic_write_json(study / "index.json", {"maps": entries}, indent=1)
    print(f"index: {index} ({sum(1 for e in entries if e['qual'])} maps are in the GPU run)")
    return EXIT_OK


def _load_index(workspace: compile_mod.Workspace) -> list[dict[str, Any]]:
    return list(json.loads((workspace.root / "index.json").read_text(encoding="utf-8"))["maps"])


def _build(
    workspace: compile_mod.Workspace, **injected: Any
) -> tuple[list[plan_mod.PoseMap], list[str], list[plan_mod.Job], dict[str, Any], list[Any]]:
    entries = _load_index(workspace)
    maps = _plan_maps(entries)
    models = injected.get("models") or installed_models(injected.get("registry"))
    if not models:
        raise compile_mod.CompileRefused(["no installed SDXL OpenPose ControlNet model was found"])
    jobs = plan_mod.jobs(maps, models)
    library_root = injected.get("library_root") or _library_root(
        injected.get("registry") or _registry()
    )
    staged = compile_mod.stage_maps(workspace, library_root, library_mod.qual_maps(entries))
    pairs = compile_mod.compile_all(
        workspace,
        jobs,
        staged,
        family_lookup=injected.get("family_lookup"),
        header_probe=injected.get("header_probe"),
    )
    return maps, models, jobs, staged, pairs


def _describe_header(
    maps: list[plan_mod.PoseMap], models: list[str], jobs: list[plan_mod.Job]
) -> list[str]:
    low, high = plan_mod.GPU_MINUTES
    return [
        f"CNET-POSE-QUAL: {len(maps)} maps x {plan_mod.SEEDS_PER_MAP} seeds x {1 + len(models) * len(plan_mod.STRENGTHS)} arms "
        f"(+ one warm-up) = {len(jobs)} jobs on {plan_mod.CHECKPOINT}; models: {', '.join(models)}",
        f"estimated GPU time: {low} to {high} min (one managed-Forge start; an estimate with no measured basis)",
    ]


def plan_command(args: argparse.Namespace, **injected: Any) -> int:
    workspace = compile_mod.prepare_workspace(Path(args.root))
    try:
        maps, models, jobs, staged, pairs = _build(workspace, **injected)
    except (compile_mod.CompileRefused, FileNotFoundError) as exc:
        problems = getattr(exc, "problems", [str(exc)])
        print("STOP: the jobs do not compile to the plan; nothing was run:")
        print("\n".join(f"  - {problem}" for problem in problems))
        return EXIT_COMPILE
    print("\n".join(_describe_header(maps, models, jobs)))
    rows = compile_mod.describe(pairs)
    for row in rows:
        units = ", ".join(row["units_summary"]) or "no ControlNet"
        print(
            f"  {row['job_id']:<44} seed {row['seed']:<11} {row['size'][0]}x{row['size'][1]} {units}"
        )
        if row["expected_warnings"]:
            print(f"      warnings: {', '.join(row['expected_warnings'])}")
    document = plan_mod.plan_document(maps, models)
    digest = compile_mod.approved_digest(pairs, document)
    atomic_write_json(
        workspace.root / "plan.json",
        {"approved_plan_sha256": digest, "models": models, "jobs": rows},
        indent=1,
    )
    print(f"\napproved plan sha256: {digest}")
    print(f"submit with: --root {workspace.root} --submit [--held] --approved-plan-sha256 {digest}")
    return EXIT_OK


def submit_command(
    args: argparse.Namespace,
    *,
    executor: Callable[..., Any] | None = None,
    guards: run_mod.Guards | None = None,
    backend_check: Callable[[], str | None] | None = None,
    **injected: Any,
) -> int:
    if not args.approved_plan_sha256:
        print(
            "STOP: --approved-plan-sha256 is required (the digest --plan printed); nothing was run."
        )
        return EXIT_REFUSED
    try:
        (guards or (run_mod.held_guards() if args.held else run_mod.Guards())).check()
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_GUARD
    why = (backend_check or _check_backend)()
    if why:
        print(f"STOP: {why}")
        return EXIT_REFUSED
    root = Path(args.root)
    if (root / "run" / "submitted.json").exists():
        print(
            f"STOP: {root / 'run'} already holds a run; it is never submitted twice. Nothing was run."
        )
        return EXIT_REFUSED
    workspace = compile_mod.prepare_workspace(root)
    try:
        maps, models, jobs, staged, pairs = _build(workspace, **injected)
    except (compile_mod.CompileRefused, FileNotFoundError) as exc:
        print("STOP: the jobs do not compile to the plan; nothing was run:")
        print("\n".join(f"  - {problem}" for problem in getattr(exc, "problems", [str(exc)])))
        return EXIT_COMPILE
    print("\n".join(_describe_header(maps, models, jobs)))
    digest = compile_mod.approved_digest(pairs, plan_mod.plan_document(maps, models))
    if digest != args.approved_plan_sha256:
        print(
            f"STOP: the compiled plan is {digest}, not the approved {args.approved_plan_sha256}; "
            "run --plan again and approve that. Nothing was run."
        )
        return EXIT_REFUSED
    descriptions = {row["job_id"]: row for row in compile_mod.describe(pairs)}
    forge = run_mod.held_session() if args.held else run_mod.ForgeSession()
    runner = executor or (lambda *a, **k: run_mod.execute(*a, forge=forge, **k))
    try:
        result = runner(workspace, pairs, descriptions, plan_sha=digest, intent_sha=digest)
    except Exception as exc:  # noqa: BLE001 - a runtime that will not start or an ambiguous dispatch stops the run
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_STOPPED
    finally:
        stop_failure = forge.shutdown()
    code = EXIT_OK
    if stop_failure:
        print(f"STOP: the managed Forge did not stop cleanly: {stop_failure}")
        code = EXIT_STOPPED
    missing = len(pairs) - sum(row.get("status") == "completed" for row in result.rows)
    print(f"{len(pairs) - missing} of {len(pairs)} pictures completed")
    if result.device_lost:
        print("STOP: the run lost the device.")
        code = EXIT_STOPPED
    elif missing:
        code = max(code, EXIT_INCOMPLETE)
    print(f"next: --root {root} --collect")
    return code


def _check_backend() -> str | None:
    from src.image_backends.image_backend_types import configured_image_backend_id

    configured = configured_image_backend_id()
    if configured != "forge_webui":
        return f"the configured image backend is {configured!r}, not forge_webui; set it in Settings first"
    return None


def _jobs_from_plan(workspace: compile_mod.Workspace) -> list[plan_mod.Job]:
    entries = _load_index(workspace)
    models = json.loads((workspace.root / "plan.json").read_text(encoding="utf-8"))["models"]
    return plan_mod.jobs(_plan_maps(entries), models)


def collect_command(args: argparse.Namespace, **injected: Any) -> int:
    workspace = compile_mod.Workspace(Path(args.root))
    try:
        document = collect_mod.collect(
            workspace,
            _jobs_from_plan(workspace),
            Path(args.jobs_db) if args.jobs_db else None,
            reader=injected.get("reader"),
        )
    except (FileNotFoundError, OSError) as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    for job in document["jobs"]:
        print(
            f"  {job['job_id']:<44} {job['status']:<10} "
            f"{'picture' if job.get('picture') else 'NO PICTURE'} {job['error'][:90]}"
        )
    print(
        f"{document['completed']} completed, {document['not_completed']} not; {workspace.root / 'collected.json'}"
    )
    for note in document["notes"]:
        print(f"NOTE: {note}")
    return EXIT_OK if not document["not_completed"] else EXIT_INCOMPLETE


def score_command(args: argparse.Namespace, **injected: Any) -> int:
    workspace = compile_mod.Workspace(Path(args.root))
    try:
        collected = json.loads((workspace.root / "collected.json").read_text(encoding="utf-8"))
        index = {e["map_id"]: e for e in _load_index(workspace)}
        document = collect_mod.score(workspace, collected, index, detector=injected.get("detector"))
    except (FileNotFoundError, OSError) as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    print(f"scored {len(document['rows'])} pictures; {workspace.root / 'scores.json'}")
    return EXIT_OK


def sitting_command(args: argparse.Namespace, **injected: Any) -> int:
    workspace = compile_mod.Workspace(Path(args.root))
    try:
        collected = json.loads((workspace.root / "collected.json").read_text(encoding="utf-8"))
        library_root = injected.get("library_root") or _library_root(_registry())
        files = {e["map_id"]: library_root / e["identity"] for e in _load_index(workspace)}
        built = sittings.build_sittings(
            workspace,
            collected,
            files,
            rating_folder=Path(args.rating_folder) if args.rating_folder else None,
            register=args.register,
            register_fn=injected.get("register_fn"),
        )
    except (FileNotFoundError, sittings.SittingRefused, OSError, ValueError) as exc:
        print(f"STOP: {type(exc).__name__}: {exc}")
        return EXIT_REFUSED
    for item in built:
        print(f"built {item['task_id']}: {item['items']} items, {item['spec']}")
        if item["registered"]:
            print(f"  registered: {item['registered']}")
        else:
            print(f"  register with: python -m tools.review_gateway_rating register {item['spec']}")
    return EXIT_OK


def verdict_command(args: argparse.Namespace) -> int:
    workspace = compile_mod.Workspace(Path(args.root))
    try:
        collected = json.loads((workspace.root / "collected.json").read_text(encoding="utf-8"))
        scores = json.loads((workspace.root / "scores.json").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        print(f"STOP: {exc}; run --collect and --score first.")
        return EXIT_REFUSED
    rows, waiting = verdict.read_rows(workspace)
    arms = verdict.table(collected, scores, rows)
    verdicts = verdict.judge(arms)
    print("\n".join(verdict.report(arms, verdicts, waiting)))
    print(f"written: {verdict.write(workspace, arms, verdicts, waiting)}")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cnet_pose", description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", default=str(DEFAULT_ROOT), help="the study folder (default ~/qual/cnet-pose)"
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--library", action="store_true", help="build the pose maps in the app's library"
    )
    action.add_argument("--plan", action="store_true", help="compile offline, print the digest")
    action.add_argument("--submit", action="store_true", help="run the jobs")
    action.add_argument("--collect", action="store_true", help="read the finished run back")
    action.add_argument("--score", action="store_true", help="re-detect each pose and score it")
    action.add_argument("--build-sitting", action="store_true", help="build the blind sittings")
    action.add_argument(
        "--verdict", action="store_true", help="unblind the answers, print the table"
    )
    parser.add_argument("--approved-plan-sha256", default="")
    parser.add_argument(
        "--held", action="store_true", help="with --submit: the app runs and its queue is held"
    )
    parser.add_argument("--jobs-db", default="")
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    parser.add_argument("--no-images", action="store_true", help="with --library: drawn maps only")
    parser.add_argument(
        "--register", action="store_true", help="with --build-sitting: register for the phone"
    )
    parser.add_argument("--rating-folder", default="")
    return parser


def main(argv: list[str] | None = None, **injected: Any) -> int:
    args = build_parser().parse_args(argv)
    if args.library:
        return library_command(args, **injected)
    if args.plan:
        return plan_command(args, **injected)
    if args.submit:
        return submit_command(args, **injected)
    if args.collect:
        return collect_command(args, **injected)
    if args.score:
        return score_command(args, **injected)
    if args.build_sitting:
        return sitting_command(args, **injected)
    return verdict_command(args)


if __name__ == "__main__":
    sys.exit(main())
