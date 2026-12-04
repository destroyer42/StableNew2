"""Operator commands of the LIM-IMAGE harness. Work happens in ``--root``, outside the repository.

    python -m tools.qualification.zimage_img2img init --root DIR --source-a PATH --prompt-a TEXT --source-b PATH --prompt-b TEXT
    python -m tools.qualification.zimage_img2img plan --root DIR
    python -m tools.qualification.zimage_img2img run --root DIR --file fp8 [--approved-plan-sha256 DIGEST --pcie-x16-confirmed]
    python -m tools.qualification.zimage_img2img run --root DIR --file bf16 [--approved-plan-sha256 DIGEST --pcie-x16-confirmed]
    python -m tools.qualification.zimage_img2img sittings --root DIR
    python -m tools.qualification.zimage_img2img report --root DIR

``plan`` and ``run`` without ``--approved-plan-sha256`` compile and check the 22 jobs, print the plan (cell, denoise,
file, source hash, size, expected warnings) and the digest, and contact nothing. ``run`` with the matching digest also
needs ``--pcie-x16-confirmed`` (the owner has checked the link is x16 Gen4); it then starts managed Forge (StableNew
must be closed: the application lock refuses otherwise), runs the group, stops Forge and updates ``manifest.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.utils.atomic_io import atomic_write_json, atomic_write_text
from tools.qualification.zimage_img2img import run as runner
from tools.qualification.zimage_img2img import sittings
from tools.qualification.zimage_img2img.plan import (
    FILES,
    Study,
    compile_all,
    describe,
    init_study,
    plan_digest,
    read_json,
)


def _preflight(stack: Any, model: str) -> None:
    from src.utils.checkpoint_identity import checkpoint_key

    titles = [str(m.get("model_name") or m.get("title") or "") for m in stack.client.get_models()]
    if checkpoint_key(model) not in {checkpoint_key(title) for title in titles}:
        raise RuntimeError(f"the checkpoint {model!r} is not listed by Forge")


def execute(
    study: Study, file: str, pairs: list, descriptions: dict, digest: str
) -> list[dict[str, Any]]:
    """Start managed Forge, run the group, stop Forge. Resource peaks are recorded, never a stop rule."""

    from tools.acceptance.img_forge_120_default_acceptance import (
        DefaultManagedRuntime,
        build_default_stack,
    )
    from tools.qualification.vid110.monitor import ResourceSampler

    runtime = DefaultManagedRuntime()  # refuses a configuration that is not managed Forge
    model = FILES[file].transformer.filename

    def stack_factory(state_dir: Path, output_dir: Path) -> Any:
        stack = build_default_stack(state_dir, output_dir)
        _preflight(stack, model)
        return stack

    try:
        runtime.start()  # holds the application lock, so the app must be closed
        return runner.run_group(
            study,
            file,
            pairs,
            descriptions,
            digest,
            stack_factory=stack_factory,
            sampler=ResourceSampler(log_path=study.run_dir(file) / "telemetry.csv"),
        )
    finally:
        runtime.stop()


def write_manifest(study: Study, digest: str) -> dict[str, Any]:
    """``manifest.json``: the approved digest and, per file group, its jobs, times and resource peaks."""

    groups = {}
    for file in FILES:
        path = study.run_dir(file) / "results.json"
        if path.is_file():
            data = read_json(path)
            jobs = data["jobs"]
            groups[file] = {
                "complete": data["complete"],
                "jobs": len(jobs),
                "not_completed": sum(job["status"] != "completed" for job in jobs),
                "flagged": [job["cell"] for job in jobs if job.get("flags")],
                "wall_seconds_total": round(sum(job.get("wall_seconds") or 0 for job in jobs), 1),
                "peaks": data.get("peaks"),
                "results": f"runs/{file}/results.json",
            }
    manifest = {"plan_sha256": digest, "groups": groups}
    atomic_write_json(study.root / "manifest.json", manifest, indent=1)
    return manifest


def build_report(study: Study) -> dict[str, Any]:
    rows, waiting = sittings.answered(study)
    cells: dict[str, dict[str, Any]] = {}
    for key, values in rows:
        cells[key["cell"]] = {
            "file": key["file"],
            "source": key["source"],
            "denoise": key["denoise"],
            "chain": "adetailer" in key["stages"],
            **values,
        }
    grid = [c for c in cells.values() if not c["chain"]]
    ok: dict[float, bool] = {}
    for cell in grid:
        good = cell.get("quality") != "worse" and cell.get("difference") != "different"
        ok[cell["denoise"]] = ok.get(cell["denoise"], True) and good
    return {
        "waiting_sittings": waiting,
        "cells": cells,
        "denoise_without_complaint_on_every_answered_cell": sorted(
            d for d, good in ok.items() if good
        ),
        "manifest": read_json(study.root / "manifest.json")
        if (study.root / "manifest.json").is_file()
        else None,
    }


def report_text(report: dict[str, Any]) -> str:
    lines = ["# LIM-IMAGE re-work rating", ""]
    if report["waiting_sittings"]:
        lines += [f"Waiting for answers: {', '.join(report['waiting_sittings'])}", ""]
    lines += ["| cell | difference | quality | problems |", "|---|---|---|---|"]
    for cell_id, cell in sorted(report["cells"].items()):
        lines.append(
            f"| {cell_id} | {cell.get('difference')} | {cell.get('quality')} | {cell.get('problems')} |"
        )
    held = report["denoise_without_complaint_on_every_answered_cell"]
    lines += [
        "",
        f"Denoise values with no 'worse' and no 'different picture': {held or 'none'}",
        "",
    ]
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zimage_img2img",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    subs = {n: commands.add_parser(n) for n in ("init", "plan", "run", "sittings", "report")}
    for sub in subs.values():
        sub.add_argument("--root", type=Path, required=True)
    for name in ("source-a", "source-b"):
        subs["init"].add_argument(f"--{name}", type=Path, required=True)
    for name in ("prompt-a", "prompt-b"):
        subs["init"].add_argument(f"--{name}", required=True)
    subs["run"].add_argument("--file", choices=tuple(FILES), required=True)
    subs["run"].add_argument("--approved-plan-sha256", default="")
    subs["run"].add_argument("--pcie-x16-confirmed", action="store_true")
    subs["sittings"].add_argument("--rating-folder", type=Path, help="default: this PC's")
    return parser


def main(argv: list[str] | None = None, *, executor: Callable[..., list] = execute) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            init_study(
                args.root,
                source_a=args.source_a,
                source_b=args.source_b,
                prompt_a=args.prompt_a,
                prompt_b=args.prompt_b,
            )
            print(json.dumps({"root": str(args.root.resolve())}))
            return 0
        study = Study(args.root.resolve())
        _ = study.settings  # a folder that is not a study is refused first
        if args.command == "sittings":
            from src.app.review_gateway_ratings import default_rating_folder

            rows = [
                row
                for file in FILES
                if (study.run_dir(file) / "results.json").is_file()
                for row in read_json(study.run_dir(file) / "results.json")["jobs"]
            ]
            folder = args.rating_folder or default_rating_folder()
            print(json.dumps(sittings.register(study, rows, folder)))
            return 0
        if args.command == "report":
            report = build_report(study)
            atomic_write_json(study.root / "report.json", report, indent=1)
            text = report_text(report)
            atomic_write_text(study.root / "report.md", text)
            print(text)
            return 0
        pairs = compile_all(study)
        digest = plan_digest([record for _cell, record in pairs])
        plan = describe(study, pairs)
        if args.command == "plan" or not args.approved_plan_sha256:
            print(
                json.dumps(
                    {"dry": True, "jobs": len(plan), "plan_sha256": digest, "plan": plan}, indent=1
                )
            )
            return 0
        if args.approved_plan_sha256 != digest:
            raise PermissionError(f"the plan is now {digest}; the approved digest does not match")
        if not args.pcie_x16_confirmed:
            raise PermissionError(
                "confirm the GPU link is x16 Gen4 first (DIAG-GPU-160), then pass --pcie-x16-confirmed"
            )
        group = [(cell, record) for cell, record in pairs if cell.file == args.file]
        descriptions = {row["cell"]: row for row in plan if row["file"] == args.file}
        rows = executor(study, args.file, group, descriptions, digest)
        write_manifest(study, digest)
        failed = sum(row["status"] != "completed" for row in rows)
        print(json.dumps({"file": args.file, "jobs": len(rows), "not_completed": failed}))
        return 1 if failed else 0
    except (OSError, ValueError, RuntimeError, KeyError, PermissionError) as error:
        print(f"zimage_img2img: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
