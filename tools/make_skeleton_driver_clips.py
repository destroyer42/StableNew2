"""Write the code-made stick-figure driver clips (one pace left, turn around, sit down, wave) and their keypoints.

    python -m tools.make_skeleton_driver_clips --out <folder> [--movement wave ...] [--size 768x1024]

121 frames at 24 fps each. CPU only; no model, no network. Existing files are never replaced.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from src.pipeline.video import resolve_ffmpeg_executable
from src.video.skeleton_driver_clips import BASE_SIZE, MOVEMENTS, SkeletonClipError, write_movement


def _size(text: str) -> tuple[int, int]:
    try:
        width, height = (int(part) for part in text.lower().split("x"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("write the size as WIDTHxHEIGHT") from exc
    return width, height


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--movement", action="append", choices=sorted(MOVEMENTS))
    parser.add_argument("--size", type=_size, default=BASE_SIZE)
    args = parser.parse_args(argv)
    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg is None:
        print("FFmpeg was not found.", file=sys.stderr)
        return 2
    try:
        for movement_id in dict.fromkeys(args.movement or MOVEMENTS):
            record = write_movement(movement_id, args.out, ffmpeg=ffmpeg, size=args.size)
            print(f"{movement_id}: {record['frames']} frames, sha256 {record['clip_sha256']}")
    except SkeletonClipError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
