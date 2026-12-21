"""CNET-SDXL-QUAL commands (design ``docs/work_packages/CNET-SDXL-QUAL_canny_depth.md``).

    python -m tools.qualification.cnet_sdxl --root DIR --plan
    python -m tools.qualification.cnet_sdxl --root DIR --submit --approved-plan-sha256 D
    python -m tools.qualification.cnet_sdxl --root DIR --collect [--jobs-db PATH]
    python -m tools.qualification.cnet_sdxl --root DIR --build-sitting [--register] [--rating-folder DIR]
    python -m tools.qualification.cnet_sdxl --root DIR --verdict

``--plan`` draws the four references, renders the Canny and Depth maps on the CPU, compiles the 24 jobs offline through the
product path and prints the one digest ``--submit`` must be given. ``--submit`` refuses while StableNew is running or anything
listens at the managed Forge's endpoint (the app must be closed), compiles again, refuses a digest that differs, then starts its
own managed Forge, runs the jobs once in its own queue (``<root>/run/state/jobs.sqlite3``) and stops the Forge. ``--collect``
reads that database read-only. ``--build-sitting`` builds two blind sittings of 12 (``--register`` hands them to the phone's
To Rate). ``--verdict`` unblinds the answers and applies the pass rule.

Exit codes: 0 ok, 1 refused, 2 stopped (device loss, a runtime that did not start), 3 refused at the guards (the app or a Forge
is up), 4 a job does not compile to the plan, 5 the run finished with pictures not completed.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.utils.atomic_io import atomic_write_json
from tools.qualification.cnet_sdxl import collect as collect_mod
from tools.qualification.cnet_sdxl import compile as compile_mod
from tools.qualification.cnet_sdxl import plan as plan_mod
from tools.qualification.cnet_sdxl import run as run_mod
from tools.qualification.cnet_sdxl import sittings, verdict

DEFAULT_ROOT = Path.home() / "qual" / "cnet-sdxl"
EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, EXIT_GUARD, EXIT_COMPILE, EXIT_INCOMPLETE = 0, 1, 2, 3, 4, 5


def _check_backend() -> str | None:
    from src.image_backends.image_backend_types import configured_image_backend_id

    configured = configured_image_backend_id()
    if configured != "forge_webui":
        return f"the configured image backend is {configured!r}, not forge_webui; set it in Settings first"
    return None


def _describe_header() -> list[str]:
    low, high = plan_mod.GPU_MINUTES
    return [
        f"CNET-SDXL-QUAL: {len(plan_mod.REFERENCES)} references x {len(plan_mod.CONTROLS)} controls x "
        f"{len(plan_mod.ARMS)} arms = {len(plan_mod.jobs())} jobs on {plan_mod.CHECKPOINT}",
        f"estimated GPU time: {low} to {high} min (one managed-Forge start; app closed; an estimate with no measured basis)",
    ]


def _compile(
    workspace: compile_mod.Workspace, **injected: Any
) -> tuple[dict[tuple[str, str], Any], list[Any]]:
    maps = compile_mod.make_maps(workspace, injected.get("service"))
    pairs = compile_mod.compile_all(
        workspace,
        maps,
        family_lookup=injected.get("family_lookup"),
        header_probe=injected.get("header_probe"),
    )
    return maps, pairs


def _save_maps(workspace: compile_mod.Workspace, maps: dict[tuple[str, str], Any]) -> None:
    atomic_write_json(
        workspace.root / "maps.json",
        {f"{r}|{c}": {"identity": m.identity, "sha256": m.sha256} for (r, c), m in maps.items()},
        indent=1,
    )


def _load_maps(workspace: compile_mod.Workspace) -> dict[tuple[str, str], Any]:
    raw = json.loads((workspace.root / "maps.json").read_text(encoding="utf-8"))
    return {
        tuple(key.split("|")): SimpleNamespace(**value)  # type: ignore[misc]
        for key, value in raw.items()
    }


def plan_command(args: argparse.Namespace, **injected: Any) -> int:
    print("\n".join(_describe_header()))
    workspace = compile_mod.prepare_workspace(Path(args.root))
    try:
        maps, pairs = _compile(workspace, **injected)
    except compile_mod.CompileRefused as exc:
        print("STOP: a job does not compile to the plan; nothing was run:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_COMPILE
    _save_maps(workspace, maps)
    rows = compile_mod.describe(pairs)
    for row in rows:
        units = ", ".join(row["units_summary"]) or "no ControlNet"
        print(f"  {row['job_id']:<28} seed {row['seed']:<11} {units}")
        if row["expected_warnings"]:
            print(f"      warnings: {', '.join(row['expected_warnings'])}")
    digest = compile_mod.approved_digest(pairs)
    atomic_write_json(
        workspace.root / "plan.json", {"approved_plan_sha256": digest, "jobs": rows}, indent=1
    )
    print(f"\napproved plan sha256: {digest}")
    print(f"submit with: --root {workspace.root} --submit --approved-plan-sha256 {digest}")
    return EXIT_OK


def submit_command(
    args: argparse.Namespace,
    *,
    executor: Callable[..., Any] | None = None,
    guards: run_mod.Guards | None = None,
    backend_check: Callable[[], str | None] = _check_backend,
    **injected: Any,
) -> int:
    print("\n".join(_describe_header()))
    if not args.approved_plan_sha256:
        print(
            "STOP: --approved-plan-sha256 is required (the digest --plan printed); nothing was run."
        )
        return EXIT_REFUSED
    try:
        (guards or run_mod.Guards()).check()
    except run_mod.RunRefused as exc:
        print(f"STOP: {exc}")
        return EXIT_GUARD
    why = backend_check()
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
        maps, pairs = _compile(workspace, **injected)
    except compile_mod.CompileRefused as exc:
        print("STOP: a job does not compile to the plan; nothing was run:")
        print("\n".join(f"  - {problem}" for problem in exc.problems))
        return EXIT_COMPILE
    digest = compile_mod.approved_digest(pairs)
    if digest != args.approved_plan_sha256:
        print(
            f"STOP: the compiled plan is {digest}, not the approved {args.approved_plan_sha256}; "
            "run --plan again and approve that. Nothing was run."
        )
        return EXIT_REFUSED
    _save_maps(workspace, maps)
    descriptions = {row["job_id"]: row for row in compile_mod.describe(pairs)}
    forge = run_mod.ForgeSession()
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


def collect_command(args: argparse.Namespace, **injected: Any) -> int:
    workspace = compile_mod.Workspace(Path(args.root))
    try:
        document = collect_mod.collect(
            workspace, Path(args.jobs_db) if args.jobs_db else None, reader=injected.get("reader")
        )
    except (FileNotFoundError, OSError) as exc:
        print(f"STOP: {exc}")
        return EXIT_REFUSED
    for job in document["jobs"]:
        print(
            f"  {job['job_id']:<28} {job['status']:<10} "
            f"{'picture' if job.get('picture') else 'NO PICTURE'} {job['error'][:90]}"
        )
    print(
        f"{document['completed']} completed, {document['not_completed']} not; {workspace.root / 'collected.json'}"
    )
    for note in document["notes"]:
        print(f"NOTE: {note}")
    return EXIT_OK if not document["not_completed"] else EXIT_INCOMPLETE


def sitting_command(args: argparse.Namespace, **injected: Any) -> int:
    workspace = compile_mod.Workspace(Path(args.root))
    try:
        collected = json.loads((workspace.root / "collected.json").read_text(encoding="utf-8"))
        maps = _load_maps(workspace)
        built = sittings.build_sittings(
            workspace,
            collected,
            maps,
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
    rows, waiting = verdict.read_rows(workspace)
    if not rows and not sittings.task_ids(workspace):
        print("STOP: no sittings were built in this folder; run --build-sitting first.")
        return EXIT_REFUSED
    result = verdict.judge(rows)
    print("\n".join(verdict.report(result, waiting)))
    print(f"written: {verdict.write(workspace, result, waiting)}")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cnet_sdxl", description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--root", default=str(DEFAULT_ROOT), help="the study folder (default ~/qual/cnet-sdxl)"
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--plan", action="store_true", help="draw, render maps, compile offline, print the digest"
    )
    action.add_argument("--submit", action="store_true", help="run the 24 jobs (app closed)")
    action.add_argument("--collect", action="store_true", help="read the finished run back")
    action.add_argument("--build-sitting", action="store_true", help="build the two blind sittings")
    action.add_argument(
        "--verdict", action="store_true", help="unblind the answers, apply the pass rule"
    )
    parser.add_argument("--approved-plan-sha256", default="")
    parser.add_argument("--jobs-db", default="")
    parser.add_argument(
        "--register", action="store_true", help="with --build-sitting: register for the phone"
    )
    parser.add_argument("--rating-folder", default="")
    return parser


def main(argv: list[str] | None = None, **injected: Any) -> int:
    args = build_parser().parse_args(argv)
    if args.plan:
        return plan_command(args, **injected)
    if args.submit:
        return submit_command(args, **injected)
    if args.collect:
        return collect_command(args, **injected)
    if args.build_sitting:
        return sitting_command(args, **injected)
    return verdict_command(args)


if __name__ == "__main__":
    sys.exit(main())
