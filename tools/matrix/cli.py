"""``python -m tools.matrix {probe,plan,write}``.  Reads registries and a plain inventory; never queues or runs jobs."""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from tools.matrix.intent import DEFAULT_SOURCE_DIR, build_intents
from tools.matrix.inventory import load_inventory
from tools.matrix.plan import build_plan, main_sha
from tools.matrix.probe import CellResult, ledger_statuses, run_probe
from tools.matrix.spec_loader import load_spec
from tools.matrix.writer import DEFAULT_OUT, write_catalogue


def format_table(results: Sequence[CellResult]) -> str:
    width = max((len(r.cell) for r in results), default=4)
    lines = [f"{'cell':<{width}}  {'outcome':<11}  validated  reason"]
    for r in results:
        reason = r.reason if len(r.reason) <= 90 else r.reason[:87] + "..."
        lines.append(
            f"{r.cell:<{width}}  {r.outcome:<11}  {'yes' if r.validated else 'no':<9}  {reason}"
        )
    return "\n".join(lines)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.matrix", description=__doc__)
    parser.add_argument("command", choices=("probe", "plan", "write"))
    parser.add_argument("--dry-run", action="store_true", help="print a short table; write nothing")
    parser.add_argument("--spec-dir", type=Path, default=None)
    parser.add_argument("--webui-root", type=Path, default=None)
    parser.add_argument(
        "--asset-cache",
        type=Path,
        default=None,
        help="asset registry cache file (read, never refreshed)",
    )
    parser.add_argument(
        "--model-root",
        type=Path,
        action="append",
        default=[],
        help="extra folder scanned for file names",
    )
    parser.add_argument("--ledger", type=Path, default=None)
    parser.add_argument("--main-sha", default=None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=DEFAULT_SOURCE_DIR,
        help="where the generated img2img test-pattern picture is written",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    from tools.qualification.system840.ledger import load_ledger

    spec = load_spec(args.spec_dir)
    inventory = load_inventory(
        webui_root=args.webui_root, asset_cache=args.asset_cache, model_roots=args.model_root
    )
    results = run_probe(spec, inventory, ledger_statuses(load_ledger(args.ledger)))
    sha = args.main_sha or main_sha()
    real_write = args.command == "write" and not args.dry_run
    with tempfile.TemporaryDirectory(prefix="matrix_src_") as scratch:
        # The test-pattern picture is only kept by a real write; the digest uses its content hash, not its path.
        intents = build_intents(
            spec, results, inventory, source_dir=args.source_dir if real_write else Path(scratch)
        )
    plan = build_plan(spec, results, sha, intents)
    for note in inventory.notes:
        print(f"note: {note}", file=sys.stderr)

    if args.command == "probe":
        print(format_table(results))
    elif args.command == "plan":
        print(format_table([r for r in results if r.outcome == "runnable"]))
        print(f"runnable {len(plan['cells'])} of {len(results)}; digest {plan['digest']}")
        for item in intents:
            if "refusal" in item:
                print(f"product refusal {item['intent']['cell']}: {item['refusal']}")
    else:
        if args.dry_run:
            print(format_table(results))
            print(
                f"dry run: would write matrix_features.json and matrix_timings.json to {args.out}; digest {plan['digest']}"
            )
        else:
            features, timings = write_catalogue(results, plan, args.out)
            print(f"wrote {features} and {timings}; digest {plan['digest']}")
    return 0
