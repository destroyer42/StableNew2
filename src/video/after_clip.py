"""VIDEO-POSTPROCESS-FAIL: what happens to a video job when a step after its clip was written fails.

The clip that exists is the result. The failed step is left out of the record and named in ``step_warnings``, a list of
plain sentences (no paths, no error text) that the job result carries and both the PC and the phone show.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.controller.runtime_state import CancellationError
from src.pipeline.video import resolve_ffmpeg_executable, run_ffmpeg

logger = logging.getLogger(__name__)

STEP_WARNINGS_KEY = "step_warnings"
#: A file another program holds open (antivirus, indexer, a player) is tried this often, waiting 0.5, 1, 2 seconds.
FILE_IN_USE_ATTEMPTS = 4
FILE_IN_USE_FIRST_WAIT_SECONDS = 0.5
_DECODE_TIMEOUT_SECONDS = 600.0


def retry_file_in_use[T](action: Callable[[], T], cancel_token: Any = None) -> T:
    """Run ``action``, again a few times when a file is held open. Any other error is raised at once."""

    wait = FILE_IN_USE_FIRST_WAIT_SECONDS
    for attempt in range(1, FILE_IN_USE_ATTEMPTS):
        try:
            return action()
        except PermissionError as exc:
            checker = getattr(cancel_token, "is_cancelled", None)
            if callable(checker) and checker():
                raise CancellationError("cancelled while a file was in use") from exc
            logger.warning(
                "A file is in use (try %d of %d): %s", attempt, FILE_IN_USE_ATTEMPTS, exc
            )
            time.sleep(wait)
            wait *= 2
    return action()


def clip_is_usable(path: str | Path) -> bool:
    """Whether the clip exists, has bytes and decodes. Without FFmpeg only the first two can be told."""

    clip = Path(path)
    try:
        if not clip.is_file() or clip.stat().st_size <= 0:
            return False
    except OSError:
        return False
    ffmpeg = resolve_ffmpeg_executable()
    if ffmpeg is None:
        return True
    completed = run_ffmpeg(
        [
            str(ffmpeg),
            "-v",
            "error",
            "-xerror",
            "-i",
            str(clip),
            "-map",
            "0:v:0",
            "-f",
            "null",
            "-",
        ],
        timeout_seconds=_DECODE_TIMEOUT_SECONDS,
    )
    return completed.returncode == 0


def step_warnings_of(result: Any, _depth: int = 0) -> list[str]:
    """Every step warning recorded anywhere in a job result, once each."""

    if _depth > 6:
        return []
    found: list[str] = []
    if isinstance(result, Mapping):
        for key, value in result.items():
            if key == STEP_WARNINGS_KEY and isinstance(value, list | tuple):
                found.extend(str(item) for item in value if str(item or "").strip())
            elif isinstance(value, Mapping | list):
                found.extend(step_warnings_of(value, _depth + 1))
    elif isinstance(result, list):
        for item in result:
            if isinstance(item, Mapping | list):
                found.extend(step_warnings_of(item, _depth + 1))
    return list(dict.fromkeys(found))


def outcome_lines(failure_reason: str, result: Any) -> list[str]:
    """The PC history's lines about how a job ended: why it failed, and any step it finished without."""

    failed = [f"Failed: {failure_reason}"] if failure_reason else []
    return [*failed, *(f"Warning: {warning}" for warning in step_warnings_of(result))]


__all__ = [
    "STEP_WARNINGS_KEY",
    "clip_is_usable",
    "outcome_lines",
    "retry_file_in_use",
    "step_warnings_of",
]
