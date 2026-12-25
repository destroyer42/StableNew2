"""Z-Image Turbo, Forge against ComfyUI. The GPU command is gated by the digest that the dry run prints.

    python -m tools.qualification.zimage_comfy run --root DIR --arm forge [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.zimage_comfy run --root DIR --arm comfy [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.zimage_comfy report --root DIR

``run`` without a digest only compiles and prints. With the digest it uses the GPU, and the application must be closed.
``report`` prints seconds and peak graphics memory per pair.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from statistics import median
from typing import Any

from tools.qualification.klein_comfy import run
from tools.qualification.klein_comfy.study import phase_dir, read_json
from tools.qualification.zimage_comfy import study


def report(root: Path) -> dict[str, Any]:
    """Seconds, peak memory and picture path of every pair. Each arm's first job also loads the model."""

    arms = {
        arm: {
            row["entry_id"]: row for row in read_json(phase_dir(root, arm) / "results.json")["jobs"]
        }
        for arm in study.ARMS
    }
    pairs = [
        {
            "entry_id": entry.entry_id,
            **{
                arm: {
                    key: rows.get(entry.entry_id, {}).get(key)
                    for key in ("status", "wall_seconds", "vram_peak_mib", "path")
                }
                for arm, rows in arms.items()
            },
        }
        for entry in study.ENTRIES
    ]
    summary = {}
    for arm in study.ARMS:
        seconds = [p[arm]["wall_seconds"] for p in pairs[1:] if p[arm]["wall_seconds"] is not None]
        peaks = [p[arm]["vram_peak_mib"] for p in pairs if p[arm]["vram_peak_mib"] is not None]
        summary[arm] = {
            "completed": sum(p[arm]["status"] == "completed" for p in pairs),
            "median_seconds_without_first": median(seconds) if seconds else None,
            "vram_peak_mib": max(peaks, default=None),
        }
    return {"study": study.STUDY_ID, "summary": summary, "pairs": pairs}


def main(argv: list[str] | None = None, *, executor: Callable[..., list] = run.execute) -> int:
    parser = argparse.ArgumentParser(
        prog="zimage_comfy",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "report"):
        subs.add_parser(name).add_argument("--root", type=Path, required=True)
    subs.choices["run"].add_argument("--arm", choices=study.ARMS, required=True)
    subs.choices["run"].add_argument("--approved-plan-sha256", default="")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "report":
            print(json.dumps(report(root), indent=1))
            return 0
        records = study.build_records(args.arm, root)
        digest = study.plan_digest(records)
        if not args.approved_plan_sha256:
            print(
                json.dumps(
                    {"dry": True, "arm": args.arm, "jobs": len(records), "plan_sha256": digest}
                )
            )
            return 0
        if args.approved_plan_sha256 != digest:
            raise PermissionError(f"the plan is now {digest}; the approved digest does not match")
        done = executor(root, args.arm, records, study.job_rows(args.arm, records))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(f"zimage_comfy: {error}", file=sys.stderr)
        return 1
    failed = sum(row["status"] != "completed" for row in done)
    print(json.dumps({"arm": args.arm, "jobs": len(done), "not_completed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
