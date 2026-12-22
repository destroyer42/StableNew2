"""KLEIN-COMFY-1 parity harness. GPU commands are gated by an approved plan digest.

    python -m tools.qualification.klein_comfy plan --root DIR
    python -m tools.qualification.klein_comfy run --root DIR --arm forge [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.klein_comfy run --root DIR --arm comfy [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.klein_comfy collect --root DIR
    python -m tools.qualification.klein_comfy build-sitting --root DIR [--register] [--rating-folder DIR]

KLEIN-COMFY-2, a negative prompt through NAG, off against on (its own folder, one phase, one digest):

    python -m tools.qualification.klein_comfy nag-plan --root DIR
    python -m tools.qualification.klein_comfy nag-run --root DIR [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.klein_comfy nag-collect --root DIR
    python -m tools.qualification.klein_comfy nag-build-sitting --root DIR [--register] [--rating-folder DIR]
    python -m tools.qualification.klein_comfy nag-verdict --root DIR

``plan`` and ``run`` without a digest only compile and print. ``run`` with the digest of that plan uses the GPU, and
the application must be closed. ``build-sitting`` without ``--register`` writes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from tools.qualification.klein_comfy import collect, nag, run, sittings, study


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="klein_comfy",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subs = parser.add_subparsers(dest="command", required=True)
    commands = ("plan", "run", "collect", "build-sitting")
    nag_commands = ("nag-plan", "nag-run", "nag-collect", "nag-build-sitting", "nag-verdict")
    for name in (*commands, *nag_commands):
        sub = subs.add_parser(name)
        sub.add_argument("--root", type=Path, required=True)
    subs.choices["run"].add_argument("--arm", choices=study.ARMS, required=True)
    for name in ("run", "nag-run"):
        subs.choices[name].add_argument("--approved-plan-sha256", default="")
    for name in ("build-sitting", "nag-build-sitting"):
        subs.choices[name].add_argument("--register", action="store_true")
        subs.choices[name].add_argument("--rating-folder", type=Path)
    return parser


def _run(
    args: argparse.Namespace, root: Path, arm: str, records: list, rows: list, executor: Callable
) -> int:
    """Print the digest, or run the phase when the approved digest is this plan's."""

    digest = study.plan_digest(records)
    if not args.approved_plan_sha256:
        print(json.dumps({"dry": True, "arm": arm, "jobs": len(records), "plan_sha256": digest}))
        return 0
    if args.approved_plan_sha256 != digest:
        raise PermissionError(f"the plan is now {digest}; the approved digest does not match")
    done = executor(root, arm, records, rows)
    failed = sum(row["status"] != "completed" for row in done)
    print(json.dumps({"arm": arm, "jobs": len(done), "not_completed": failed}))
    return 1 if failed else 0


def main(argv: list[str] | None = None, *, executor: Callable[..., list] = run.execute) -> int:
    args = _parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command in ("plan", "nag-plan"):
            is_nag = args.command == "nag-plan"
            facts = nag.plan(root) if is_nag else study.plan(root)
            root.mkdir(parents=True, exist_ok=True)
            (root / ("nag_plan.json" if is_nag else "plan.json")).write_text(
                json.dumps(facts, indent=1), encoding="utf-8"
            )
            print(json.dumps(facts))
        elif args.command == "run":
            records = study.build_records(args.arm, root)
            rows = study.job_rows(args.arm, records)
            return _run(args, root, args.arm, records, rows, executor)
        elif args.command == "nag-run":
            records, rows = nag.build_jobs(root)
            return _run(args, root, nag.PHASE, records, rows, executor)
        elif args.command == "nag-collect":
            print(json.dumps(nag.summary(nag.collect(root))))
        elif args.command == "nag-verdict":
            print(json.dumps(nag.verdict(root)))
        elif args.command == "collect":
            document = collect.collect_pictures(root)
            summary = {
                "pictures": {arm: len(rows) for arm, rows in document["arms"].items()},
                "missing": document["missing"],
            }
            if (root / "sittings").is_dir():
                summary["verdict"] = collect.verdict(root)
            print(json.dumps(summary))
        else:
            build = nag.build_sitting if args.command.startswith("nag-") else sittings.build_sitting
            folder = args.rating_folder
            if args.register and folder is None:
                from src.app.review_gateway_ratings import default_rating_folder

                folder = default_rating_folder()
            print(json.dumps(build(root, folder, register=args.register)))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(f"klein_comfy: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
