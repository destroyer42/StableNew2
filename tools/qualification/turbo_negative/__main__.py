"""TURBO-NEGATIVE harness. The GPU command is gated by an approved plan digest; one model at a time.

    python -m tools.qualification.turbo_negative plan --root DIR --model qwen-turbo
    python -m tools.qualification.turbo_negative run --root DIR --model qwen-turbo [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.turbo_negative collect --root DIR --model qwen-turbo
    python -m tools.qualification.turbo_negative build-sitting --root DIR --model qwen-turbo [--register --prepared]
    python -m tools.qualification.turbo_negative verdict --root DIR --model qwen-turbo

Models: qwen-turbo, zimage-turbo, and qwen-20b (three reference pictures at CFG 4, no sitting).  ``plan``, and ``run``
without a digest, only print.  ``run`` with the digest uses the GPU and needs the application closed; it starts its own
ComfyUI and stops it.  To stop it early, create a file named ``stop`` in DIR/MODEL.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from tools.qualification.turbo_negative import run, sitting, study


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="turbo_negative",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run", "collect", "build-sitting", "verdict"):
        sub = subs.add_parser(name)
        sub.add_argument("--root", type=Path, required=True)
        sub.add_argument("--model", choices=study.MODELS, required=True)
    subs.choices["run"].add_argument("--approved-plan-sha256", default="")
    subs.choices["build-sitting"].add_argument("--register", action="store_true")
    subs.choices["build-sitting"].add_argument("--prepared", action="store_true")
    subs.choices["build-sitting"].add_argument("--rating-folder", type=Path)
    return parser


def _run(args: argparse.Namespace, root: Path, executor: Callable[..., list]) -> int:
    jobs, digest = study.build_jobs(args.model), study.plan_digest(args.model)
    if not args.approved_plan_sha256:
        print(json.dumps({"dry": True, "jobs": len(jobs), "plan_sha256": digest}))
        return 0
    if args.approved_plan_sha256 != digest:
        raise PermissionError(f"the plan is now {digest}; the approved digest does not match")
    rows = executor(root, args.model, jobs)
    problems = [f"{r['job_id']}: {r['error']}" for r in rows if r["status"] != "completed"]
    print(json.dumps({"jobs": len(jobs), "drawn": len(rows) - len(problems), "problems": problems}))
    return 0 if len(rows) == len(jobs) and not problems else 1


def main(argv: list[str] | None = None, *, executor: Callable[..., list] = run.execute) -> int:
    args = _parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "run":
            return _run(args, root, executor)
        if args.command == "plan":
            print(json.dumps(study.plan(args.model)))
        elif args.command == "collect":
            print(json.dumps(sitting.summary(sitting.collect(root, args.model))))
        elif args.command == "verdict":
            print(json.dumps(sitting.verdict(root, args.model)))
        else:
            folder = args.rating_folder
            if args.register and folder is None:
                from src.app.review_gateway_ratings import default_rating_folder

                folder = default_rating_folder()
            facts = sitting.build_sitting(
                root, args.model, folder, register=args.register, prepared=args.prepared
            )
            print(json.dumps(facts))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(f"turbo_negative: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
