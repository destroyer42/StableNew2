"""PHONE-MOTION PM-1: ``motion_harvest``, Harvest from the phone's Harvest lane (design section 3).

A control about one item, so its file is re-hashed first. It runs the desktop's harvest service (``harvest_motion``
through the application's one Video Workflow controller, so there is one Motion Library store): CPU only, no NJR, no
GPU. Nothing here holds a queue or a runner.

* ``prepare`` without marks answers the clip's facts, or why it cannot be harvested, before anything is marked.
* ``prepare`` with ``first_s`` and ``last_s`` (the seconds of the first and last frame, **both included**) answers the
  frames the PC would cut. Confirming it, or a ``queue`` step made while the PC was away, harvests on a one-slot
  background worker (``prep_worker``); the record stays ``in_progress`` until that ends.
* A success marks the item's Harvest-lane entry done, as the desktop lane does, and is written to a small result file
  by receipt id, so a replayed or restarted request is answered and nothing is harvested twice (the engine also reuses
  an identical cut).

Refusals are ``choice_unavailable`` or ``source_changed`` with ``result.motion_harvest = {code}``. The phone words
each code itself: harvest messages can name PC paths and are never sent. The PC's content filter is not applied
(owner decision OD-M11).
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
)
from src.app.phone_control.prep_worker import PrepWorker
from src.app.review_gateway_protocol import ControlRequest, scrub_text
from src.learning.learning_record import LearningRecordWriter
from src.review.clip_job import clip_source_job
from src.review.review_desk_lanes import HARVEST_LANE, DeskLaneItem, save_lane_move
from src.review.review_lanes import WAITING, LaneIndex, media_of
from src.review.review_lists import CLIP, DONE_LANE, load_review_lists
from src.utils.atomic_io import atomic_write_text
from src.video.motion_intent import length_policy
from src.video.motion_library.harvest import (
    STATUS_DUPLICATE,
    STATUS_REUSED,
    HarvestOutcome,
    HarvestRequest,
)
from src.video.motion_library.harvest_service import HarvestSourceInfo, HarvestSourceRef
from src.video.motion_library.harvest_window import (
    UNIT_FRAMES,
    WindowError,
    plan_cadence,
    rate_label,
    rate_text,
    resolve_window,
)
from src.video.motion_library.hashing import HashCancelled, sha256_file
from src.video.motion_library.models import CADENCE_NATIVE, clean_text
from src.video.motion_library.store import LibraryError
from src.video.motion_source_plan import frame_from_seconds
from src.video.workflow_catalog_wan_animate2 import WAN_ANIMATE2_DRIVE_ID

log = logging.getLogger(__name__)

CONTROL = "motion_harvest"
#: Beside the sync ledger: one small file a finished harvest, by receipt id.
RESULT_FOLDER = "motion_harvest"
MAX_NAME = 120
MAX_LABEL = 40
MAX_EXISTING = 20
#: Sources whose facts are kept, so a request asked again every few seconds does not probe its clip each time.
KEEP_OPENED = 8
#: Why a clip, a window or a harvest is refused (``result.motion_harvest.code``): closed, never harvest text.
CODES = frozenset(
    {
        "library_unavailable",
        "variable_frame_rate",
        "frame_rate_unknown",
        "window_invalid",
        "window_empty",
        "window_outside",
        "window_too_long",
        "output_too_large",
        "source_changed",
        "probe_failed",
        "harvest_failed",
    }
)
_ENGINE_CODES = {
    "file_missing": "source_changed",
    "unsupported_file": "probe_failed",
    "ffmpeg_unavailable": "probe_failed",
    "no_frames_in_window": "window_outside",
    "frame_too_large": "output_too_large",
}
_RECEIPT = re.compile(r"[A-Za-z0-9-]{1,64}")
LANE_DONE = "done"
LANE_KEPT = "kept"
LANE_FAILED = "failed"


def refusal(code: str) -> ActionRefused:
    code = _ENGINE_CODES.get(code, code)
    code = code if code in CODES else "harvest_failed"
    detail = "source_changed" if code == "source_changed" else "choice_unavailable"
    return ActionRefused(detail, result={"code": code})


def shown_name(value: str) -> str:
    """A movement's name as the phone shows it: no path, and no separator (the wire refuses one)."""

    return re.sub(r"[\\/]", "-", scrub_text(value, MAX_NAME)) or "movement"


@dataclass(frozen=True)
class Marks:
    """What the phone asked, checked. ``first_s``/``last_s`` are ``None`` on a facts-only prepare."""

    first_s: float | None = None
    last_s: float | None = None
    name: str = ""
    label: str = ""


@dataclass(frozen=True)
class Cut:
    """One harvest, ready to run."""

    path: Path
    digest: str
    start: int
    end: int  # exclusive
    name: str
    label: str
    lineage: Any


def marks_of(params: Mapping[str, Any]) -> Marks:
    seconds: list[float | None] = []
    for key in ("first_s", "last_s"):
        value = params.get(key)
        if value is not None and (type(value) not in (int, float) or value < 0):
            raise ActionRefused("setting_invalid")
        seconds.append(None if value is None else float(value))
    if (seconds[0] is None) != (seconds[1] is None):
        raise ActionRefused("setting_invalid")
    words = []
    for key, limit in (("name", MAX_NAME), ("label", MAX_LABEL)):
        value = params.get(key, "")
        if not isinstance(value, str) or len(value) > limit:
            raise ActionRefused("setting_invalid")
        words.append(clean_text(value, limit))
    return Marks(seconds[0], seconds[1], words[0], words[1])


def follow_seconds(video: Any) -> float | None:
    """The longest clip of the Follow a driving video picker default, which following a movement would use."""

    try:
        for record in video.list_workflow_specs():
            if record.get("workflow_id") == WAN_ANIMATE2_DRIVE_ID:
                policy = length_policy(record.get("frame_count"))
                return None if policy is None else round(policy.maximum / policy.fps, 3)
    except Exception as error:  # noqa: BLE001 - only the hint is missing
        log.debug("The follow engine's length is unknown (%s)", type(error).__name__)
    return None


def mark_done(context: ControlContext, digest: str) -> str:
    """The row the desktop's Harvest lane writes after a save: Mark done, a held item staying held.

    ``done``: written now, or the item already was. ``kept``: the item is not in the Harvest lane, so nothing is
    written. ``failed``: the movement is saved but the lane could not be written.
    """

    records = context.records_path
    assert records is not None and context.ledger is not None
    try:
        index = LaneIndex(Path(context.ledger.path))
        try:
            index.catch_up(records)
            entry = next((found for found in index.entries() if found.digest == digest), None)
        finally:
            index.close()
        if entry is None or entry.lane not in (HARVEST_LANE, DONE_LANE):
            return LANE_KEPT
        if entry.lane == DONE_LANE:
            return LANE_DONE
        save_lane_move(
            LearningRecordWriter(records),
            DeskLaneItem(entry, WAITING),
            load_review_lists(),
            lane_id=DONE_LANE,
            batch_of_job=context.batch_of_job,
            repository=context.repository,
        )
    except (OSError, ValueError, sqlite3.Error) as error:
        log.warning("A harvested lane item was not marked done (%s)", type(error).__name__)
        return LANE_FAILED
    return LANE_DONE


class MotionHarvestHandler(ControlHandler):
    def __init__(
        self,
        worker: PrepWorker | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._worker = worker or PrepWorker("PhoneMotionHarvest")
        self._clock = clock
        self._lock = threading.Lock()
        self._opened: OrderedDict[tuple[str, str], HarvestSourceInfo] = OrderedDict()

    @property
    def worker(self) -> PrepWorker:
        """The one background slot Harvest and Follow share (PM-3), so their CPU work never overlaps."""

        return self._worker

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
        return found if isinstance(found, dict) and found.get("asset_id") else None

    # -- the request --------------------------------------------------------------------------------------------

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        if (
            context.video is None
            or context.ledger is None
            or context.records_path is None
            or item is None
        ):
            raise ActionRefused("control_unavailable")
        if request.settings or request.recipe is not None or request.suggestion:
            raise ActionRefused("setting_unknown")
        marks = marks_of(request.params)
        if marks.first_s is None and request.step != "prepare":
            raise refusal("window_empty")
        path, digest = item
        if media_of(str(path)) != CLIP:
            raise ActionRefused("operation_unsupported")
        info = self._open(context, path, digest)
        facts = info.facts
        assert facts is not None
        if facts.fps_is_variable_suspected:
            raise refusal("variable_frame_rate")
        rate = info.rate
        if rate is None:
            raise refusal("frame_rate_unknown")
        answer: dict[str, Any] = {
            "fps": float(rate),
            "rate": rate_text(rate),
            "existing": self._existing(context, digest),
        }
        for key, value in (
            ("frame_count", info.frame_count),
            (
                "seconds",
                None if facts.duration_seconds is None else round(facts.duration_seconds, 3),
            ),
            ("follow_max_s", follow_seconds(context.video)),
        ):
            if value is not None:
                answer[key] = value
        if marks.first_s is None:

            def unmarked(_receipt: str) -> Mapping[str, Any]:
                raise refusal("window_empty")  # a facts answer has nothing to confirm

            return CompiledAction(
                (),
                (
                    "Mark Start and End on the clip.",
                    "Nothing is queued; the original is not changed.",
                ),
                (),
                (CONTROL, digest),
                reprocess=False,
                kind="followup",
                title="Harvest a movement",
                result=answer,
                apply=unmarked,
            )
        cut, seconds = self._cut(info, rate, marks, path, digest)
        frames = cut.end - cut.start
        answer.update(
            start=cut.start,
            end=cut.end,
            frames=frames,
            seconds=round(seconds, 3),
            reuse=any(
                (found["start"], found["end"]) == (cut.start, cut.end)
                for found in answer["existing"]
            ),
        )

        def apply(receipt_id: str) -> Mapping[str, Any]:
            done = self.done_before(context, receipt_id)
            if done is not None:
                return done
            found = self._worker.run(
                receipt_id, lambda cancel: self._harvest(context, cut, receipt_id, cancel)
            )
            return dict(found)

        one = frames == 1
        return CompiledAction(
            (),
            (
                f"Frames {cut.start}–{cut.end - 1}: {frames} frame{'' if one else 's'}, "
                f"{seconds:.1f} s at {rate_label(rate)}.",
                "Saved to the Motion Library on the PC. A saved movement cannot be removed.",
                "Nothing is queued; the original is not changed.",
            ),
            (),
            # What the library already holds is not part of this: it changes while the harvest runs.
            (CONTROL, digest, str(cut.start), str(cut.end), rate_text(rate), cut.name, cut.label),
            reprocess=False,
            kind="followup",
            title="Harvest movement",
            result=answer,
            apply=apply,
        )

    def _open(self, context: ControlContext, path: Path, digest: str) -> HarvestSourceInfo:
        """The library, then the clip's facts with its job as a claim History can verify."""

        try:
            context.video.motion_library()
        except (LibraryError, OSError) as error:
            raise refusal("library_unavailable") from error
        key = (str(path), digest)
        with self._lock:
            info = self._opened.get(key)
        if info is not None:
            return info
        try:
            job = clip_source_job(path, repository=context.repository)
        except Exception as error:  # noqa: BLE001 - without a claim the lineage is only weaker
            log.debug("A harvested clip's job is unknown (%s)", type(error).__name__)
            job = ""
        opened: HarvestSourceInfo = context.video.open_harvest_source(
            HarvestSourceRef(path=str(path), label=path.name, job_id=job, surface="review_gateway")
        )
        if not opened.ok or opened.facts is None:
            raise refusal("probe_failed" if path.is_file() else "source_changed")
        if opened.sha256 != digest:
            raise refusal("source_changed")
        with self._lock:
            self._opened[key] = opened
            while len(self._opened) > KEEP_OPENED:
                self._opened.popitem(last=False)
        return opened

    def _existing(self, context: ControlContext, digest: str) -> list[dict[str, Any]]:
        """The movements already cut from this clip, read from the library each time."""

        found = []
        for asset in context.video.motion_library().harvests_of(digest):
            harvest = asset.harvest
            if harvest is None or harvest.cadence != CADENCE_NATIVE:
                continue
            found.append(
                {
                    "asset_id": asset.asset_id,
                    "name": shown_name(asset.display_name),
                    "start": harvest.start_frame,
                    "end": harvest.end_frame,
                }
            )
        return found[:MAX_EXISTING]

    def _cut(
        self, info: HarvestSourceInfo, rate: Fraction, marks: Marks, path: Path, digest: str
    ) -> tuple[Cut, float]:
        """The frames nearest the two marked times, both included, by the harvest's own arithmetic."""

        assert marks.first_s is not None and marks.last_s is not None
        try:
            window = resolve_window(
                start=frame_from_seconds(marks.first_s, rate),
                end=frame_from_seconds(marks.last_s, rate) + 1,
                unit=UNIT_FRAMES,
                rate=rate,
                frame_count=info.frame_count,
                count_is_reliable=info.frame_count_reliable,
            )
            plan = plan_cadence(window.frames, rate, CADENCE_NATIVE)
        except WindowError as error:
            raise refusal(error.code) from error
        cut = Cut(
            path,
            digest,
            window.start_frame,
            window.end_frame,
            marks.name,
            marks.label,
            info.lineage,
        )
        return cut, plan.duration_seconds

    # -- the work (on the worker's thread) -------------------------------------------------------------------------

    def _harvest(
        self, context: ControlContext, cut: Cut, receipt_id: str, cancel: threading.Event
    ) -> dict[str, Any]:
        try:
            if sha256_file(cut.path, cancel) != cut.digest:
                raise refusal("source_changed")
        except (OSError, HashCancelled) as error:
            raise refusal("source_changed") from error
        # OD-M5: a name is not required.
        name = cut.name or cut.label or f"Movement, {self._clock():%Y-%m-%d %H:%M}"
        outcome: HarvestOutcome = context.video.harvest_motion_window(
            HarvestRequest(
                source_path=str(cut.path),
                start=cut.start,
                end=cut.end,
                unit=UNIT_FRAMES,
                cadence=CADENCE_NATIVE,
                name=name,
                annotations={"motion_label": cut.label} if cut.label else {},
                lineage=cut.lineage,
            ),
            cancel,
        )
        if not outcome.ok or outcome.plan is None:
            log.warning("A phone harvest was not saved (%s: %s)", outcome.status, outcome.code)
            raise refusal(outcome.code)
        asset = context.video.motion_library().get(outcome.asset_id)
        if asset is None:
            raise refusal("harvest_failed")
        not_applied = []
        if outcome.status in (STATUS_REUSED, STATUS_DUPLICATE):
            if cut.name and cut.name != asset.display_name:
                not_applied.append("name")
            if cut.label and cut.label != asset.motion_label:
                not_applied.append("label")
        result = {
            "status": outcome.status,
            "asset_id": asset.asset_id,
            "name": shown_name(asset.display_name),
            "frames": outcome.plan.output_frames,
            "seconds": round(outcome.plan.duration_seconds, 3),
            "start": cut.start,
            "end": cut.end,
            "not_applied": not_applied,
            "lane": mark_done(context, cut.digest),
        }
        target = self._result_file(context, receipt_id)
        if target is not None:
            try:
                atomic_write_text(target, json.dumps(result))
            except OSError as error:
                # Asked again, it harvests again, and the engine reuses the cut.
                log.warning("A harvest's receipt was not written (%s)", type(error).__name__)
        return result


HANDLER = MotionHarvestHandler()

__all__ = [
    "CODES",
    "CONTROL",
    "HANDLER",
    "RESULT_FOLDER",
    "Marks",
    "MotionHarvestHandler",
    "follow_seconds",
    "mark_done",
    "marks_of",
    "refusal",
]
