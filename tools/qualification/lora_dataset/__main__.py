"""plan, cull and export a character LoRA dataset (LORA-ID-03).

``plan`` writes the prompts and captions. Another run makes one picture per id (``<id>.png``).
``cull`` scores them with ident_score, ``export`` writes the dataset the trainer reads.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from src.characters.dataset.cull import check_thresholds, cull_folder, find_pictures
from src.characters.dataset.export import export_dataset
from src.characters.dataset.faces import BUCKETS
from src.characters.dataset.plan import build_plan
from src.utils.atomic_io import atomic_write_json
from tools.qualification.ident_score import models
from tools.qualification.ident_score.__main__ import parse_threshold
from tools.qualification.ident_score.score import Detector, score_images


def _read(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def parse_cuts(values: Sequence[str]) -> Any:
    """``parse_threshold`` plus ``bucket=none`` for a bucket with no cut."""
    none = {value.removesuffix("=none") for value in values if value.endswith("=none")}
    if none - set(BUCKETS):
        raise ValueError(f"unknown bucket in --threshold: {sorted(none - set(BUCKETS))}")
    cuts = parse_threshold([value for value in values if not value.endswith("=none")])
    if not none:
        return cuts
    if isinstance(cuts, float):
        cuts = dict.fromkeys(BUCKETS, cuts)
    return {**(cuts or {}), **dict.fromkeys(none)}


def main(argv: Sequence[str] | None = None, *, detector: Detector | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lora_dataset", description=(__doc__ or "").splitlines()[0]
    )
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("plan")
    planner.add_argument("--spec", type=Path, required=True)
    planner.add_argument("--seed", type=int, default=0)
    planner.add_argument("--out", type=Path, required=True)
    culler = commands.add_parser("cull")
    culler.add_argument("--plan", type=Path, required=True)
    culler.add_argument("--pictures", type=Path, required=True)
    culler.add_argument(
        "--threshold",
        nargs="+",
        required=True,
        help="a number, or bucket=number for front and three_quarter; side views have no cut",
    )
    culler.add_argument("--data-dir", type=Path, default=models.DEFAULT_DATA_DIR)
    culler.add_argument("--threads", type=int, default=4)
    culler.add_argument("--out", type=Path, required=True)
    exporter = commands.add_parser("export")
    exporter.add_argument("--plan", type=Path, required=True)
    exporter.add_argument("--cull", type=Path, required=True)
    exporter.add_argument("--pictures", type=Path, required=True)
    exporter.add_argument("--held-out", type=int, help="default: the plan's number")
    exporter.add_argument("--allow-unbalanced", action="store_true")
    exporter.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            plan = build_plan(_read(args.spec), root=args.spec.parent, seed=args.seed)
            atomic_write_json(args.out, plan)
            print(f"{len(plan['items'])} pictures planned in {args.out}")
        elif args.command == "cull":
            thresholds = check_thresholds(parse_cuts(args.threshold))
            found = detector or models.load_detector(args.data_dir, threads=args.threads)
            result = cull_folder(
                _read(args.plan),
                args.pictures,
                thresholds,
                lambda references, pictures: score_images(
                    references, pictures, threshold=thresholds, detector=found
                ),
            )
            atomic_write_json(args.out, result)
            print(f"kept {len(result['kept'])}, dropped {len(result['dropped'])}")
            for problem in result["balance_problems"]:
                print(f"not balanced: {problem}")
        else:
            plan = _read(args.plan)
            manifest = export_dataset(
                plan,
                _read(args.cull),
                find_pictures(plan, args.pictures),
                args.out,
                held_out=args.held_out,
                allow_unbalanced=args.allow_unbalanced,
            )
            trained = len(manifest["pictures"]) - len(manifest["held_out"])
            print(f"wrote {trained} training and {len(manifest['held_out'])} held-out pictures")
    except (ValueError, OSError, KeyError, models.ModelRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
