"""CLIP-REVIEW CR-4: ``use_frame``, the clip screen's **Frame** (design sections 6 and 9).

A control about one clip item, whose file is re-hashed first. It keeps the clip's **last frame** or **this frame** (the
time the phone was paused at) as a new PNG with lineage ``(job_id, artifact_sha256, frame number)`` in ``clip_stills``
under the Output root, a folder the review gateway publishes as ordinary images, so Make video and the Rework actions
apply to it. The clip's bytes are never changed. It is not a generation job: no NJR, no queue, no runner, no GPU.

* The phone sends a time; the PC rounds it to a frame (``frame_number``) and says which one, and whether the picture is
  the frame the job recorded (the exact generated pixels, while the file exists and the clip is what the job generated)
  or is **decoded from the video** (a smoothed, trimmed, looped or upscaled clip, or one whose frame the 7-day clean-up
  recycled).
* ``prepare`` answers that, and a ``confirm`` (or a ``queue`` step made while the PC was away) writes the picture. The
  extraction is a bounded child process on the one background slot the Motion Library's harvest uses
  (``prep_worker``), and it **waits while a job is running**: the record stays ``in_progress`` and is asked again.
* The picture's name is made of the clip's digest and the frame, and each receipt's outcome is written beside the sync
  ledger, so a replayed or repeated request finds its picture and writes nothing: one file per frame.

Refusals are ``choice_unavailable`` or ``source_changed`` with ``result.use_frame = {code}``; the phone words each code
itself, because tool messages can name PC paths.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from src.app.phone_control import motion_harvest
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    StillWorking,
)
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.queue_depth import jobs_running
from src.app.review_gateway_protocol import ControlRequest
from src.review.clip_frames import (
    PICK_AT,
    PICK_LAST,
    SOURCE_RECORDED,
    ClipFrameError,
    frame_number,
    frame_path,
    keep_frame,
    usable_recorded_frame,
)
from src.review.clip_job import clip_source_job
from src.review.review_lanes import media_of
from src.review.review_lists import CLIP
from src.utils.atomic_io import atomic_write_text
from src.video.driving_video_inspection import ISSUE_FFPROBE_UNAVAILABLE, inspect_driving_video
from src.video.motion_library.hashing import HashCancelled, sha256_file

log = logging.getLogger(__name__)

CONTROL = "use_frame"
#: Beside the sync ledger: one small file a finished request, by receipt id.
RESULT_FOLDER = "use_frame"
#: Clips whose facts are kept, so a request asked again every few seconds does not probe its clip each time.
KEEP_OPENED = 8
STATUS_SAVED = "saved"
STATUS_EXISTING = "existing"
#: Why a clip or a frame is refused (``result.use_frame.code``): closed, never tool text.
CODES = frozenset(
    {
        "time_outside",
        "frame_rate_unknown",
        "variable_frame_rate",
        "probe_failed",
        "ffmpeg_unavailable",
        "clip_unreadable",
        "frame_unavailable",
        "source_changed",
        "use_frame_failed",
    }
)
_ENGINE_CODES = {"bad_time": "time_outside", "cancelled": "use_frame_failed"}
_RECEIPT = re.compile(r"[A-Za-z0-9-]{1,64}")


def refusal(code: str) -> ActionRefused:
    code = _ENGINE_CODES.get(code, code)
    code = code if code in CODES else "use_frame_failed"
    detail = "source_changed" if code == "source_changed" else "choice_unavailable"
    return ActionRefused(detail, result={"code": code})


@dataclass(frozen=True)
class Ask:
    """What the phone asked, checked: ``last``, or ``at`` a paused time."""

    pick: str
    time_s: float | None = None


def ask_of(params: Mapping[str, Any]) -> Ask:
    pick = params.get("frame")
    seconds = params.get("time_s")
    if pick == PICK_LAST and seconds is None:
        return Ask(PICK_LAST)
    # A bool is not a time; JavaScript sends a whole number for 0 and for 3.
    if (
        pick == PICK_AT
        and seconds is not None
        and type(seconds) in (int, float)
        and math.isfinite(seconds)
        and seconds >= 0
    ):
        return Ask(PICK_AT, float(seconds))
    raise ActionRefused("setting_invalid")


@dataclass(frozen=True)
class Opened:
    """A clip's facts: its frame timeline, and the job the evidence proves made it (``""`` when none does)."""

    rate: Fraction
    frames: int
    variable: bool
    job_id: str


def _rate(facts: Any) -> Fraction | None:
    try:
        if facts.fps_rational:
            value = Fraction(facts.fps_rational)
        elif facts.reported_fps:
            value = Fraction(str(facts.reported_fps)).limit_denominator(1001)
        else:
            return None
    except (ValueError, ZeroDivisionError):
        return None
    return value if value > 0 else None


class UseFrameHandler(ControlHandler):
    def __init__(self, worker: PrepWorker | None = None) -> None:
        self._worker = worker or PrepWorker("PhoneUseFrame")
        self._lock = threading.Lock()
        self._opened: OrderedDict[tuple[str, str], Opened] = OrderedDict()

    # -- the receipt --------------------------------------------------------------------------------------------

    def _result_file(self, context: ControlContext, receipt_id: str) -> Path | None:
        if context.ledger is None or not _RECEIPT.fullmatch(receipt_id):
            return None
        return Path(context.ledger.path).parent / RESULT_FOLDER / f"{receipt_id}.json"

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        path = self._result_file(context, receipt_id)
        if path is None:
            return None
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return found if isinstance(found, dict) and found.get("name") else None

    # -- the request --------------------------------------------------------------------------------------------

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if context.output_root is None or context.ledger is None or item is None:
            raise ActionRefused("control_unavailable")
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        ask = ask_of(request.params)
        path, digest = item
        if media_of(str(path)) != CLIP:
            raise ActionRefused("operation_unsupported")
        opened = self._open(context, path, digest)
        last = ask.pick == PICK_LAST
        if not last and opened.variable:
            raise refusal("variable_frame_rate")  # a time on a varying timeline is not one frame
        try:
            frame = (
                opened.frames - 1
                if last
                else frame_number(ask.time_s or 0.0, opened.rate, opened.frames)
            )
        except ClipFrameError as error:
            raise refusal(error.code) from error
        recorded = usable_recorded_frame(
            context.repository, opened.job_id, path, frame, opened.frames
        )
        how = SOURCE_RECORDED if recorded is not None else "decoded"
        moment = float(Fraction(frame) / opened.rate)
        if last:
            which = f"The clip's last frame: frame {frame}, at {moment:.2f} s."
        else:
            which = (
                f"The frame at {ask.time_s or 0.0:.2f} s: frame {frame}, at {moment:.2f} s "
                "(the first frame is 0)."
            )
        taken = (
            "Taken from the frames the job saved: the exact picture it made."
            if recorded is not None
            else "Decoded from the video."
        )
        lines = (
            which,
            taken,
            "Saved as a new picture on the PC and offered in Review. The clip is not changed.",
            "Nothing is queued.",
        )
        answer: dict[str, Any] = {
            "frame": frame,
            "frames": opened.frames,
            "seconds": round(moment, 3),
            "fps": float(opened.rate),
            "source": how,
            "existing": frame_path(context.output_root, digest, frame).is_file(),
        }

        def apply(receipt_id: str) -> Mapping[str, Any]:
            done = self.done_before(context, receipt_id)
            if done is not None:
                return done
            # Never during a running job: the record stays unanswered and is asked again (an extraction that has
            # begun is let finish).
            if not self._worker.started(receipt_id) and _busy(context):
                raise StillWorking
            found = self._worker.run(
                receipt_id,
                lambda cancel: self._save(
                    context, path, digest, opened, frame, last, recorded, receipt_id, cancel
                ),
            )
            return dict(found)

        return CompiledAction(
            (),
            tuple(lines),
            (),
            (CONTROL, digest, str(frame), how),
            reprocess=False,
            kind="followup",
            title="Use a frame",
            result=answer,
            apply=apply,
        )

    def _open(self, context: ControlContext, path: Path, digest: str) -> Opened:
        """The clip's frame timeline, then its job as a claim History can verify."""

        key = (str(path), digest)
        with self._lock:
            found = self._opened.get(key)
        if found is not None:
            return found
        inspection = inspect_driving_video(path, frame_count=0)
        facts = inspection.facts
        if facts is None:
            if any(issue.code == ISSUE_FFPROBE_UNAVAILABLE for issue in inspection.issues):
                raise refusal("ffmpeg_unavailable")
            raise refusal("probe_failed" if path.is_file() else "source_changed")
        rate = _rate(facts)
        if rate is None:
            raise refusal("frame_rate_unknown")
        frames = facts.frame_count
        if frames is None or frames < 1:
            raise refusal("probe_failed")
        try:
            job = clip_source_job(path, repository=context.repository)
        except Exception as error:  # noqa: BLE001 - without a claim the lineage is only weaker
            log.debug("A clip's job is unknown (%s)", type(error).__name__)
            job = ""
        opened = Opened(rate, int(frames), bool(facts.fps_is_variable_suspected), job)
        with self._lock:
            self._opened[key] = opened
            while len(self._opened) > KEEP_OPENED:
                self._opened.popitem(last=False)
        return opened

    # -- the work (on the worker's thread) -------------------------------------------------------------------------

    def _save(
        self,
        context: ControlContext,
        path: Path,
        digest: str,
        opened: Opened,
        frame: int,
        last: bool,
        recorded: Path | None,
        receipt_id: str,
        cancel: threading.Event,
    ) -> dict[str, Any]:
        assert context.output_root is not None
        try:
            if sha256_file(path, cancel) != digest:
                raise refusal("source_changed")
        except (OSError, HashCancelled) as error:
            raise refusal("source_changed") from error
        try:
            kept = keep_frame(
                context.output_root,
                path,
                artifact_sha256=digest,
                frame=frame,
                rate=opened.rate,
                last=last,
                job_id=opened.job_id,
                recorded=recorded,
                cancel=cancel,
            )
        except ClipFrameError as error:
            log.warning("A phone frame was not kept (%s)", error.code)
            raise refusal(error.code) from error
        result = {
            "status": STATUS_SAVED if kept.written else STATUS_EXISTING,
            "frame": frame,
            "frames": opened.frames,
            "seconds": round(float(Fraction(frame) / opened.rate), 3),
            "source": kept.source,
            "name": kept.path.name,
            "width": kept.width,
            "height": kept.height,
        }
        target = self._result_file(context, receipt_id)
        if target is not None:
            try:
                atomic_write_text(target, json.dumps(result))
            except OSError as error:
                # Asked again, it finds the picture and writes nothing.
                log.warning("A frame's receipt was not written (%s)", type(error).__name__)
        return result


def _busy(context: ControlContext) -> bool:
    return context.repository is not None and jobs_running(context.repository)


#: The one background slot Harvest and Follow share, so their CPU work and this never overlap.
HANDLER = UseFrameHandler(motion_harvest.HANDLER.worker)

__all__ = [
    "CODES",
    "CONTROL",
    "HANDLER",
    "RESULT_FOLDER",
    "Ask",
    "UseFrameHandler",
    "ask_of",
    "refusal",
]
