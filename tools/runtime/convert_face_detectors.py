"""Convert Forge's two detector files to ONNX, once, with Forge's own Python (COMFY-FACEPASS, section 2).

Run it with the managed Forge interpreter, which already has ultralytics and ``onnx``::

    <forge venv>/python -B tools/runtime/convert_face_detectors.py --source-dir <dir with the .pt files> \
        --work-dir <empty temp dir> --output-dir <webui root>/models/StableNewAux/face-pass-detectors

The source files are pickles, so their SHA-256 is checked against ``config/managed_forge_runtime.json`` before anything
loads them. Only copies in ``--work-dir`` are loaded: the exporter writes beside its input. Nothing is installed or
downloaded (ultralytics is told not to), nothing runs on the GPU, and the report compares the environment's package list
before and after. An existing output file is never overwritten. The converted files are AGPL-3.0, like their sources, and
are never committed. Uses the standard library only until the export itself.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_CONTRACT = ROOT / "config" / "managed_forge_runtime.json"
MODELS = ("face_yolov8n.pt", "hand_yolov8n.pt")
# Dynamic input size, opset 17, no graph simplification (it needs a package that is not installed), no built-in
# box suppression: the app suppresses boxes itself.
EXPORT_SETTINGS = {
    "format": "onnx",
    "dynamic": True,
    "opset": 17,
    "simplify": False,
    "nms": False,
    "device": "cpu",
}


class ConversionError(RuntimeError):
    pass


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package_list() -> list[str]:
    return sorted(f"{item.metadata['Name']}=={item.version}" for item in metadata.distributions())


def pinned_sources(path: Path = RUNTIME_CONTRACT) -> dict[str, str]:
    files = json.loads(path.read_text(encoding="utf-8"))["detectors"]["files"]
    return {name: str(files[name]) for name in MODELS}


def offline_environment(work_dir: Path) -> dict[str, str]:
    """What ultralytics reads at import time, so it must be set before the import."""

    return {
        "YOLO_AUTOINSTALL": "false",
        "YOLO_OFFLINE": "true",
        "YOLO_CONFIG_DIR": str(work_dir / "yolo-config"),
        "MPLCONFIGDIR": str(work_dir / "matplotlib"),
        "CUDA_VISIBLE_DEVICES": "-1",
    }


def _export_with_ultralytics(weights: Path) -> Path:
    from ultralytics import YOLO

    return Path(YOLO(str(weights)).export(**EXPORT_SETTINGS))


def convert(
    source_dir: Path,
    work_dir: Path,
    output_dir: Path,
    *,
    pins: Mapping[str, str],
    exporter: Callable[[Path], Path] = _export_with_ultralytics,
) -> dict[str, dict[str, object]]:
    source_dir, work_dir, output_dir = (
        source_dir.resolve(),
        work_dir.resolve(),
        output_dir.resolve(),
    )
    for label, target in (("work", work_dir), ("output", output_dir)):
        if target == source_dir or target.is_relative_to(source_dir):
            raise ConversionError(f"the {label} folder must be outside the source folder")
    existing = [name for name in pins if (output_dir / Path(name).with_suffix(".onnx")).exists()]
    if existing:
        raise ConversionError(f"already converted, nothing overwritten: {', '.join(existing)}")
    for name, expected in pins.items():
        if sha256_of(source_dir / name) != expected:
            raise ConversionError(f"{name} does not have its pinned SHA-256; it was not loaded")
    work_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, dict[str, object]] = {}
    exported: list[tuple[Path, str]] = []
    for name, expected in pins.items():
        copy = work_dir / name
        shutil.copyfile(source_dir / name, copy)
        if sha256_of(copy) != expected:
            raise ConversionError(f"the copy of {name} differs from its source")
        onnx_path = exporter(copy)
        exported.append((onnx_path, onnx_path.name))
        results[name] = {
            "source_sha256": expected,
            "converted_name": onnx_path.name,
            "converted_sha256": sha256_of(onnx_path),
            "converted_bytes": onnx_path.stat().st_size,
        }
    # Both exports succeeded before either file is published.
    output_dir.mkdir(parents=True, exist_ok=True)
    for onnx_path, file_name in exported:
        shutil.copyfile(onnx_path, output_dir / file_name)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert the face and hand detector files to ONNX once."
    )
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    environment = offline_environment(args.work_dir.resolve())
    for name in (
        "YOLO_CONFIG_DIR",
        "MPLCONFIGDIR",
    ):  # ultralytics falls back to another place if one is absent
        Path(environment[name]).mkdir(parents=True, exist_ok=True)
    os.environ.update(environment)
    sys.dont_write_bytecode = True  # running Forge's interpreter must not write into Forge's folder
    before = package_list()
    try:
        results = convert(args.source_dir, args.work_dir, args.output_dir, pins=pinned_sources())
    except (ConversionError, OSError) as exc:
        print(f"conversion refused: {exc}", file=sys.stderr)
        return 1
    after = package_list()
    print(
        json.dumps(
            {"detectors": results, "packages": len(before), "packages_unchanged": before == after},
            indent=2,
        )
    )
    return 0 if before == after else 1


if __name__ == "__main__":
    raise SystemExit(main())
