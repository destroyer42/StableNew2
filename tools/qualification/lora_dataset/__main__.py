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

from src.utils.atomic_io import atomic_write_json
from tools.qualification.ident_score import models
from tools.qualification.ident_score.__main__ import PICTURE_SUFFIXES, parse_threshold
from tools.qualification.ident_score.score import Detector, score_images
from tools.qualification.lora_dataset.cull import check_thresholds, cull
from tools.qualification.lora_dataset.export import DEFAULT_HELD_OUT, export_dataset
from tools.qualification.lora_dataset.plan import PlanRefused, build_plan, file_sha256


def _read(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def find_pictures(plan: dict[str, Any], folder: Path) -> dict[str, Path]:
    """``<id>`` plus a picture suffix, for every plan id that has one."""
    ids = {item["id"] for item in plan["items"]}
    found: dict[str, Path] = {}
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() in PICTURE_SUFFIXES and path.stem in ids:
            if path.stem in found:
                raise PlanRefused(f"two pictures for {path.stem}")
            found[path.stem] = path
    return found


def cull_folder(
    plan: dict[str, Any], folder: Path, thresholds: Any, detector: Detector
) -> dict[str, Any]:
    for reference in plan["references"]:
        if file_sha256(Path(reference["path"])) != reference["sha256"]:
            raise PlanRefused(f"reference changed since the plan: {reference['path']}")
    pictures = find_pictures(plan, folder)
    report = score_images(
        [reference["path"] for reference in plan["references"]],
        list(pictures.values()),
        threshold=thresholds,
        detector=detector,
    )
    records = dict(zip(pictures, report["items"], strict=True))
    result = cull(plan, records, thresholds)
    result["picture_sha256"] = {key: file_sha256(path) for key, path in pictures.items()}
    result["buckets"] = report["buckets"]
    return result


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
        "--threshold", nargs="+", required=True, help="a number, or one bucket=number for each"
    )
    culler.add_argument("--data-dir", type=Path, default=models.DEFAULT_DATA_DIR)
    culler.add_argument("--threads", type=int, default=4)
    culler.add_argument("--out", type=Path, required=True)
    exporter = commands.add_parser("export")
    exporter.add_argument("--plan", type=Path, required=True)
    exporter.add_argument("--cull", type=Path, required=True)
    exporter.add_argument("--pictures", type=Path, required=True)
    exporter.add_argument("--held-out", type=int, default=DEFAULT_HELD_OUT)
    exporter.add_argument("--allow-unbalanced", action="store_true")
    exporter.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            plan = build_plan(_read(args.spec), root=args.spec.parent, seed=args.seed)
            atomic_write_json(args.out, plan)
            print(f"{len(plan['items'])} pictures planned in {args.out}")
        elif args.command == "cull":
            thresholds = check_thresholds(parse_threshold(args.threshold))
            detector = detector or models.load_detector(args.data_dir, threads=args.threads)
            result = cull_folder(_read(args.plan), args.pictures, thresholds, detector)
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
