"""KLEIN-COMFY-1 parity harness. GPU commands are gated by an approved plan digest.

    python -m tools.qualification.klein_comfy plan --root DIR
    python -m tools.qualification.klein_comfy run --root DIR --arm forge [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.klein_comfy run --root DIR --arm comfy [--approved-plan-sha256 DIGEST]
    python -m tools.qualification.klein_comfy collect --root DIR
    python -m tools.qualification.klein_comfy build-sitting --root DIR [--register] [--rating-folder DIR]

``plan`` and ``run`` without a digest only compile and print. ``run`` with the digest of that plan uses the GPU, and
the application must be closed. ``build-sitting`` without ``--register`` writes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path

from tools.qualification.klein_comfy import collect, run, sittings, study


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="klein_comfy",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run", "collect", "build-sitting"):
        sub = subs.add_parser(name)
        sub.add_argument("--root", type=Path, required=True)
    subs.choices["run"].add_argument("--arm", choices=study.ARMS, required=True)
    subs.choices["run"].add_argument("--approved-plan-sha256", default="")
    subs.choices["build-sitting"].add_argument("--register", action="store_true")
    subs.choices["build-sitting"].add_argument("--rating-folder", type=Path)
    return parser


def main(argv: list[str] | None = None, *, executor: Callable[..., list] = run.execute) -> int:
    args = _parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "plan":
            facts = study.plan(root)
            root.mkdir(parents=True, exist_ok=True)
            (root / "plan.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
            print(json.dumps(facts))
        elif args.command == "run":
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
                raise PermissionError(
                    f"the plan is now {digest}; the approved digest does not match"
                )
            rows = executor(root, args.arm, records, study.job_rows(args.arm, records))
            failed = sum(row["status"] != "completed" for row in rows)
            print(json.dumps({"arm": args.arm, "jobs": len(rows), "not_completed": failed}))
            return 1 if failed else 0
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
            folder = args.rating_folder
            if args.register and folder is None:
                from src.app.review_gateway_ratings import default_rating_folder

                folder = default_rating_folder()
            print(json.dumps(sittings.build_sitting(root, folder, register=args.register)))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(f"klein_comfy: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
