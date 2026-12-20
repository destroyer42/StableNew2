"""CLI: ``python -m tools.qualification.ident_score --reference R.png --pictures A.png folder/ --out DIR``.

Run it from the repository root with a Python that has onnxruntime and insightface (on the PC, the managed Forge venv).
It writes ``report.json`` and ``sheet.png`` into ``--out``. CPU only; nothing is downloaded.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from PIL import Image

from src.characters.dataset.faces import PICTURE_SUFFIXES
from src.utils.atomic_io import atomic_write_json
from tools.qualification.ident_score import models
from tools.qualification.ident_score.score import (
    BUCKETS,
    Detector,
    Threshold,
    score_clip,
    score_images,
)
from tools.qualification.ident_score.sheet import write_sheet


def parse_threshold(values: Sequence[str] | None) -> Threshold:
    """``None``, one number for every bucket, or ``bucket=number`` entries."""
    if not values:
        return None
    if len(values) == 1 and "=" not in values[0]:
        return float(values[0])
    result: dict[str, float] = {}
    for value in values:
        bucket, _, number = value.partition("=")
        if bucket not in BUCKETS or not number:
            raise ValueError(f"--threshold takes a number or {'|'.join(BUCKETS)}=number: {value}")
        result[bucket] = float(number)
    return result


def expand(paths: Sequence[str]) -> list[Path]:
    found: list[Path] = []
    for entry in map(Path, paths):
        if entry.is_dir():
            found += sorted(p for p in entry.iterdir() if p.suffix.lower() in PICTURE_SUFFIXES)
        else:
            found.append(entry)
    if not found:
        raise ValueError("no pictures to score")
    return found


def main(argv: Sequence[str] | None = None, *, detector: Detector | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ident_score", description=(__doc__ or "").splitlines()[0]
    )
    parser.add_argument("--reference", nargs="+", required=True, help="1 to 8 reference pictures")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pictures", nargs="+", help="picture files or folders")
    source.add_argument("--clip", help="one video file")
    parser.add_argument("--every-nth-frame", type=int, default=8)
    parser.add_argument("--threshold", nargs="+", help="a number, or bucket=number; no default")
    parser.add_argument("--data-dir", type=Path, default=models.DEFAULT_DATA_DIR)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    crops: list[Image.Image] = []
    try:
        threshold = parse_threshold(args.threshold)
        detector = detector or models.load_detector(args.data_dir, threads=args.threads)
        if args.clip:
            report = score_clip(
                args.reference,
                args.clip,
                args.every_nth_frame,
                threshold=threshold,
                detector=detector,
                crops=crops,
            )
        else:
            report = score_images(
                args.reference,
                expand(args.pictures),
                threshold=threshold,
                detector=detector,
                crops=crops,
            )
    except (ValueError, OSError, models.ModelRefused) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    report["models"] = {name: pin.sha256 for name, pin in models.pinned_files().items()}
    args.out.mkdir(parents=True, exist_ok=True)
    atomic_write_json(args.out / "report.json", report)
    write_sheet(args.out / "sheet.png", report["items"], crops)
    for name, row in report["buckets"].items():
        print(
            f"{name}: n={row['n']} median={row['median']} min={row['min']} under={row['share_under']}"
        )
    print(
        f"no face {report['counts']['no_face']}, more than one face {report['counts']['multiple_faces']}"
    )
    print(f"wrote {args.out / 'report.json'} and sheet.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
