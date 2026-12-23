"""Runs the one identity scorer there is (``tools.qualification.ident_score``) as a bounded child on the CPU.

It runs in the managed Forge's Python, which holds insightface; Forge itself is neither started nor asked. The tool checks
its three model files by SHA-256 and never downloads. Its report and contact sheet go to a temporary folder that is deleted
with the faces in it; only the number is kept.
"""

from __future__ import annotations

import json
import logging
import statistics
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from src.app.face_match.failures import EXPECTED
from src.app.face_match.references import PICTURE_SUFFIXES
from src.app.face_match.words import NO_FACE, NO_REFERENCE_FACE, SCORED, FaceMatch
from src.assets.controlnet_identity import IDENTITY_MODELS, ROOT_FORGE_INSIGHTFACE

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]
TIMEOUT_SECONDS = 600
THREADS = 2
EVERY_NTH_FRAME = 8
_USED = ("det_10g.onnx", "w600k_r50.onnx", "1k3d68.onnx")


class ScoreStopped(Exception):
    """The run was cancelled (a job started, the switch, or closing): asked again later."""


class ScoreFailed(Exception):
    """The scorer could not say anything about this file."""


def match_of_report(report: dict[str, Any]) -> FaceMatch:
    """A picture's number, or the middle one of a clip's sampled frames that show a face."""

    scores = [float(i["score"]) for i in report["items"] if i.get("score") is not None]
    if not scores:
        return FaceMatch(NO_FACE)
    return FaceMatch(SCORED, max(-1.0, min(1.0, round(statistics.median(scores), 4))))


class IdentScorer:
    def __init__(self, install_dir: Path | None = None) -> None:
        self._install_dir = install_dir

    def _install(self) -> Path:
        if self._install_dir is None:
            from src.utils.managed_forge_runtime import load_manifest, managed_install_dir

            self._install_dir = managed_install_dir(load_manifest())
        return self._install_dir

    def _python(self) -> Path:
        folder, name = ("Scripts", "python.exe") if sys.platform == "win32" else ("bin", "python")
        return self._install() / "venv" / folder / name

    def _data(self) -> Path:
        return self._install() / "data" / "models" / "insightface"

    def installed(self) -> bool:
        """The interpreter, insightface and the three model files are there (by name and size; the run checks the hash)."""

        try:
            venv = self._python().parents[1]
            packages = [venv / "Lib/site-packages", *venv.glob("lib/python*/site-packages")]
            sizes = {
                Path(item.relative).name: (item.relative, item.size)
                for model in IDENTITY_MODELS.values()
                for item in model.files
                if item.root == ROOT_FORGE_INSIGHTFACE and item.relative.startswith("buffalo_l/")
            }
            return (
                self._python().is_file()
                and any((folder / "insightface").is_dir() for folder in packages)
                and all(
                    (self._data() / "models" / sizes[name][0]).stat().st_size == sizes[name][1]
                    for name in _USED
                )
            )
        except EXPECTED:  # no managed Forge, or nothing readable in it: not installed
            return False

    def score(
        self, path: Path, references: Sequence[Path], cancel: Callable[[], bool]
    ) -> FaceMatch:
        from src.utils.managed_process import run_bounded

        with tempfile.TemporaryDirectory(prefix="stablenew-face-") as made:
            out = Path(made) / "out"
            source = (
                ["--pictures", str(path)]
                if path.suffix.lower() in PICTURE_SUFFIXES
                else ["--clip", str(path), "--every-nth-frame", str(EVERY_NTH_FRAME)]
            )
            outcome = run_bounded(
                [
                    str(self._python()),
                    "-m",
                    "tools.qualification.ident_score",
                    "--reference",
                    *map(str, references),
                    *source,
                    "--data-dir",
                    str(self._data()),
                    "--threads",
                    str(THREADS),
                    "--out",
                    str(out),
                ],
                timeout_seconds=TIMEOUT_SECONDS,
                max_stdout_bytes=256 * 1024,
                max_stderr_bytes=64 * 1024,
                keep_output_tail=True,
                cwd=ROOT,
                below_normal=True,
                cancel=cancel,
            )
            if outcome.cancelled:
                raise ScoreStopped
            if outcome.returncode != 0:
                # The tool names the file in its message, so only its kind is used or logged.
                said = outcome.stderr
                text = said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said)
                if "refused: reference " in text and "need exactly one" in text:
                    return FaceMatch(NO_REFERENCE_FACE)
                raise ScoreFailed(f"the scorer ended with code {outcome.returncode}")
            try:
                return match_of_report(json.loads((out / "report.json").read_bytes()))
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise ScoreFailed("the scorer's report is unreadable") from error
