"""Which Output Library items are a job's authoritative outputs, for phone publishing (PHONE-FAST).

Finished images and clips below the Output root are published, in the job output folders and in any folder the owner
made (each is a phone section). StableNew's working files are not (``WORKING``), and are withdrawn if they were sent:

* the folders directly under the root that it fills with inputs and intermediates (prepared video and driving-video
  sources, eval plan media, storyboard and continue-clip frames);
* temporary and hidden folders, wherever they are;
* the Photo Optimize workspace, except an asset's results;
* conditioning and sequence folders inside a run folder (an owner's folder may use those names), and an upscale's
  or a RIFE smoothing pass's temporary folder there (VID-FINISH, BUG-CONTINUE-PUBLISH: removed when the pass ends,
  but indexed while it runs).

A video job also leaves working files beside its result: the frames Comfy saved, the un-smoothed clip behind a RIFE
result, and a sequence's (a Continue clip's, a storyboard's) segment clips. None is something to review. They are
recognized without the job database:

* every image under the ``movie_clips`` route is a frame (that route's outputs are movies);
* an image a video manifest of its own run folder lists in ``frame_paths``, or names as the clip's poster
  (``thumbnail_path``), is a frame, whatever the route;
* a clip a manifest records as retained, or (for manifests written before ``retained_paths`` existed) a clip listed
  after the first of an interpolated result, is the un-smoothed source (VID-FINISH: or the untrimmed, unlooped or
  not yet upscaled one);
* a clip the run folder's sequence ledger (``sequence_state.json``) records as a segment, or as the native-rate movie
  behind a smoothed one, once that ledger records the assembled movie. The assembled (or smoothed) movie is the one
  item; a sequence that never assembled keeps its segments, its only result.

Eval outputs are not published either (RG-170): they are rated blind in the phone's "To rate" tab, and the Review inbox
would show their model and workflow. They are anything under the ``video_eval`` run folders, and any output whose run
manifest names a job that an eval's ``run.json`` lists.

REVIEW-LANES LANES-H: an image that is one of a job's stage versions (``src/review/stage_groups.py``) is published with
its place in the group (``job_stage_reader``). While its job runs, an earlier version waits, so a group is never shown
half-made, the same rule that holds back an image that could still be a video frame.

Only files below the Output root are read. Anything unreadable excludes nothing. Blocking file work for the sync
worker, never Tk.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.app.clip_frames import is_frame_route, is_unrecorded_run_frame, names_of, recorded_frames
from src.app.review_gateway_protocol import RUN_ID
from src.app.site_media_files import SiteOutputError, inside, open_scoped
from src.app.site_output_library import LibraryItem
from src.review.stage_groups import (
    FINAL,
    StageMember,
    enabled_stage_types,
    job_image_stages,
    member_of,
    recorded_job_id,
)
from src.state.output_routing import (
    KNOWN_OUTPUT_ROUTE_DIRS,
    OUTPUT_ROUTE_PHOTO_OPTIMIZE,
)
from src.video.video_eval_run import EVAL_OUTPUT_FOLDER, RUN_MANIFEST_NAME

log = logging.getLogger(__name__)

#: Ledger states for an item that is deliberately never sent.
FRAME = "frame"
RETAINED = "retained"
EVAL = "eval_output"
WORKING = "working_file"

#: Folders directly under the Output root that StableNew fills with inputs and intermediates. Literals, so the sync
#: worker does not import the video modules that write them; a test checks them against those modules' own names.
_WORKING_FOLDERS = frozenset(
    {
        "prepared_video_sources",
        "prepared_driving_videos",
        "eval_plans",
        "storyboards",
        "continue_frames",
    }
)
_ROUTES = frozenset(route.casefold() for route in KNOWN_OUTPUT_ROUTE_DIRS)
#: Working folders inside a run folder.
_RUN_WORKING_FOLDERS = frozenset({"conditioning", "sequence"})
_SVD_TEMP_FOLDER = "_svd_temp"
#: Temporary folders a pass makes beside the clip it works on: SeedVR2 upscaling and RIFE smoothing.
_WORK_SUFFIXES = ("_upscale_work", "_smooth_work")
#: The sequence ledger in a run folder (``src.video.sequence_ledger``), and its schema.
_SEQUENCE_LEDGER = "sequence_state.json"
_SEQUENCE_SCHEMA = "stablenew.video_sequence_ledger.v1"

_MANIFEST_LIMIT = 8 * 1024 * 1024
_CACHED_FOLDERS = 256
#: How Comfy's ``SaveImage`` names a file (``name_00001_.png``).
_NUMBERED_FRAME = re.compile(r"_\d{5}_?\.(png|jpe?g|webp)$", re.IGNORECASE)
#: A clip's manifest follows its frames by the time smoothing takes: about a minute, never half an hour.
_FRAME_HOLD_US = 30 * 60 * 1_000_000


def may_be_unrecorded_frame(item: LibraryItem, now_us: int) -> bool:
    """An image that could be a running video job's frame: named as Comfy names frames, with no StableNew metadata.

    Comfy writes its graph into each frame's ``prompt`` text chunk, which the index reads as ``legacy`` text, so
    such an image counts while it is new (OUTPUT-INDEX-FRAMES: held as ``unknown`` only, every clip sent one).
    """

    if item.kind != "image" or _NUMBERED_FRAME.search(item.path) is None:
        return False
    if item.provenance == "unknown":
        return True
    return item.provenance == "legacy" and now_us - item.effective_time < _FRAME_HOLD_US


#: Job states after which a job writes nothing more.
_FINISHED = frozenset({"completed", "failed", "cancelled"})
_IMAGE_LIMIT = 64 * 1024 * 1024
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})


@dataclass(frozen=True)
class StageFacts:
    """An image's place in its job's stage group, and whether that job is over (and completed)."""

    member: StageMember
    finished: bool
    completed: bool

    @property
    def wait(self) -> bool:
        """An earlier version of a job still running waits: the group is not complete yet."""

        return not self.finished and self.member.role != FINAL

    @property
    def grouped(self) -> bool:
        """A job that failed or was stopped leaves its images ungrouped: its final may never come."""

        return not self.finished or self.completed


StageOf = Callable[[Path], StageFacts | None]


def job_stage_reader(repository: Any) -> StageOf:
    """REVIEW-LANES: an image's stage group, from its embedded metadata and the immutable NJR snapshot of the job its
    job id names (read only). ``None`` when it is in no group or anything cannot be read."""

    from src.utils.image_metadata import extract_embedded_metadata

    def read(path: Path) -> StageFacts | None:
        if (
            path.suffix.lower() not in _IMAGE_SUFFIXES
            or not 0 < path.stat().st_size <= _IMAGE_LIMIT
        ):
            return None
        found = extract_embedded_metadata(path)
        payload = found.payload if found.status == "ok" else None
        if not isinstance(payload, Mapping) or not (job_id := recorded_job_id(payload)):
            return None
        entry = repository.get_job(job_id)
        snapshot = getattr(entry, "snapshot", None)
        if entry is None or not isinstance(snapshot, Mapping):
            return None
        member = member_of(payload, job_image_stages(enabled_stage_types(snapshot)))
        if member is None:
            return None
        status = str(getattr(entry.status, "value", entry.status) or "").lower()
        return StageFacts(member, status in _FINISHED, status == "completed")

    return read


def _is_working(parts: tuple[str, ...]) -> bool:
    """Whether this Output-relative path is in one of StableNew's working folders."""

    folders = [part.casefold() for part in parts[:-1]]
    if not folders:
        return False
    if folders[0] in _WORKING_FOLDERS:
        return True
    if any(name == _SVD_TEMP_FOLDER or name.startswith(".") for name in folders):
        return True
    if folders[:2] == [OUTPUT_ROUTE_PHOTO_OPTIMIZE.casefold(), "workspace"]:
        return not (len(folders) == 5 and folders[2] == "assets" and folders[4] == "outputs")
    # A route, or a run folder from before the routes, directly under the root.
    in_job_folders = folders[0] in _ROUTES or RUN_ID.fullmatch(parts[0]) is not None
    return in_job_folders and (
        not _RUN_WORKING_FOLDERS.isdisjoint(folders[1:])
        or any(name.endswith(_WORK_SUFFIXES) for name in folders[1:])
    )


def is_temporary_path(rel_path: str) -> bool:
    """Whether this Output-relative path is in a folder a pass makes for itself and removes when it ends: a hidden
    folder (``.ffmpeg_frames_x``, ``.asm_x``), ``_svd_temp``, and an upscale's or a RIFE smoothing pass's work
    folder (``frames``, ``rife/rife_input`` and ``rife/rife_output`` are inside it). Judged by the path alone, so
    it answers the same for a file that is gone. These are the per-clip PNG frame folders: tens of thousands of
    files a day, none of them anything to review, and each gone within the hour."""

    parts = Path(rel_path).parts
    folders = [part.casefold() for part in parts[:-1]]
    if not folders:
        return False
    if any(name == _SVD_TEMP_FOLDER or name.startswith(".") for name in folders):
        return True
    in_job_folders = folders[0] in _ROUTES or RUN_ID.fullmatch(parts[0]) is not None
    return in_job_folders and any(name.endswith(_WORK_SUFFIXES) for name in folders[1:])


def _sequence_retained(payload: Mapping[str, Any]) -> set[str]:
    """The segment clips and the native-rate movie a sequence ledger records, once it records the assembled movie."""

    if payload.get("schema") != _SEQUENCE_SCHEMA:
        return set()
    assembly = payload.get("assembly")
    if not isinstance(assembly, Mapping) or not assembly.get("output_path"):
        return set()
    clips: list[Any] = []
    segments = payload.get("segments")
    for segment in segments if isinstance(segments, list) else ():
        clip = segment.get("clip") if isinstance(segment, Mapping) else None
        if isinstance(clip, Mapping):
            clips.append(clip.get("path"))
    native = assembly.get("native")
    if isinstance(native, Mapping):
        clips.append(native.get("output_path"))
    return names_of(clips) - names_of([assembly.get("output_path")])


def _listed(payload: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """``(frame and poster names, retained clip names)`` one video manifest records; both empty for any other."""

    if not payload.get("video_path"):
        return set(), set()
    artifact = payload.get("artifact")
    retained = names_of(artifact.get("retained_paths")) if isinstance(artifact, Mapping) else set()
    videos = payload.get("video_paths")
    if payload.get("interpolation") and isinstance(videos, list):
        retained |= names_of(videos[1:])
    return recorded_frames(payload), retained


def _job_ids(value: Any, depth: int = 0) -> set[str]:
    """Every ``job_id`` recorded anywhere in a manifest: video manifests keep it under their compiled workflow."""

    found: set[str] = set()
    if depth < 6 and isinstance(value, Mapping):
        for key, inner in value.items():
            if key == "job_id" and isinstance(inner, str) and inner:
                found.add(inner)
            else:
                found |= _job_ids(inner, depth + 1)
    return found


def _output_names(payload: Mapping[str, Any]) -> set[str]:
    artifact = payload.get("artifact")
    artifact = artifact if isinstance(artifact, Mapping) else {}
    names = names_of([payload.get("video_path"), payload.get("path"), artifact.get("primary_path")])
    for listed in (
        payload.get("video_paths"),
        payload.get("output_paths"),
        payload.get("gif_paths"),
        artifact.get("output_paths"),
    ):
        names |= names_of(listed)
    return names


class SourceFilter:
    def __init__(self, output_root: Path) -> None:
        self._root = output_root
        #: manifests folder -> ((its mtime, the sequence ledger's) when read, frame names, retained names,
        #: output name -> job ids)
        self._folders: dict[
            Path,
            tuple[tuple[int, int | None], frozenset[str], frozenset[str], dict[str, set[str]]],
        ] = {}
        #: The eval run files seen (folder, mtime) and the job ids they list.
        self._eval_seen: tuple[tuple[str, int], ...] = ()
        self._eval_ids: frozenset[str] = frozenset()

    @staticmethod
    def is_temporary(relative: str) -> bool:
        """``is_temporary_path``: never recorded in the ledger (its file is gone soon, and was never work)."""

        return is_temporary_path(relative)

    def is_eval_output(self, relative: str) -> bool:
        """Whether the file at this Output-relative path belongs to a video eval."""

        parts = Path(relative).parts
        if not parts or ".." in parts:
            return False
        if parts[0].casefold() == EVAL_OUTPUT_FOLDER:
            return True
        jobs = self._recorded((self._root / relative).parent / "manifests")[2]
        recorded = jobs.get(parts[-1].casefold())
        if not recorded:
            return False
        return not recorded.isdisjoint(self._eval_job_ids())

    def exclusion(self, item: LibraryItem) -> str:
        """``EVAL``, ``FRAME``, ``RETAINED``, ``WORKING`` or ``""`` (publish it)."""

        return self.exclusion_of(item.path, item.kind)

    def exclusion_of(self, rel_path: str, kind: str) -> str:
        """``exclusion`` for a path below the Output root; it still answers for a file that is gone."""

        parts = Path(rel_path).parts
        if not parts or ".." in parts:
            return ""
        if self.is_eval_output(rel_path):
            return EVAL
        if kind == "image" and (is_frame_route(parts[0]) or is_unrecorded_run_frame(parts[-1])):
            return FRAME
        frames, retained, _jobs = self._recorded((self._root / rel_path).parent / "manifests")
        name = parts[-1].casefold()
        if kind == "image" and name in frames:
            return FRAME
        if kind == "video" and name in retained:
            return RETAINED
        # Last, so a frame or un-smoothed clip is recognized as one wherever its run folder is.
        return WORKING if _is_working(parts) else ""

    def _read_json(self, path: Path) -> Mapping[str, Any] | None:
        try:
            with open_scoped(self._root, path) as stream:
                raw = stream.read(_MANIFEST_LIMIT + 1)
            payload = json.loads(raw) if len(raw) <= _MANIFEST_LIMIT else None
        except (OSError, SiteOutputError, ValueError, RecursionError):
            log.debug("Review gateway publish could not read a run manifest")
            return None
        return payload if isinstance(payload, Mapping) else None

    def _eval_job_ids(self) -> frozenset[str]:
        try:
            runs = sorted((self._root / EVAL_OUTPUT_FOLDER).glob(f"*/{RUN_MANIFEST_NAME}"))
            seen = tuple((path.parent.name, path.stat().st_mtime_ns) for path in runs)
        except OSError:
            return self._eval_ids
        if seen == self._eval_seen:
            return self._eval_ids
        found: set[str] = set()
        for path in runs:
            jobs = (self._read_json(path) or {}).get("jobs")
            if isinstance(jobs, list):
                found.update(
                    job["job_id"]
                    for job in jobs
                    if isinstance(job, Mapping) and isinstance(job.get("job_id"), str)
                )
        self._eval_seen, self._eval_ids = seen, frozenset(found)
        return self._eval_ids

    def _recorded(self, folder: Path) -> tuple[frozenset[str], frozenset[str], dict[str, set[str]]]:
        empty: tuple[frozenset[str], frozenset[str], dict[str, set[str]]] = (
            frozenset(),
            frozenset(),
            {},
        )
        sequence = folder.parent / _SEQUENCE_LEDGER
        try:
            ledger_stamp = sequence.stat().st_mtime_ns
        except OSError:
            ledger_stamp = None
        try:
            stamp = (folder.stat().st_mtime_ns, ledger_stamp)
            known = self._folders.get(folder)
            if known is not None and known[0] == stamp:
                return known[1], known[2], known[3]
            inside(self._root, folder)
            files = list(folder.glob("*.json"))
        except (OSError, SiteOutputError):
            return empty
        frames: set[str] = set()
        retained: set[str] = set()
        jobs: dict[str, set[str]] = {}
        if ledger_stamp is not None:
            retained |= _sequence_retained(self._read_json(sequence) or {})
        for path in files:
            payload = self._read_json(path)
            if payload is not None:
                found, kept = _listed(payload)
                frames |= found
                retained |= kept
                job_ids = _job_ids(payload)
                if job_ids:
                    for output in _output_names(payload):
                        jobs.setdefault(output, set()).update(job_ids)
        if len(self._folders) >= _CACHED_FOLDERS:
            self._folders.pop(next(iter(self._folders)))
        self._folders[folder] = (stamp, frozenset(frames), frozenset(retained), jobs)
        return frozenset(frames), frozenset(retained), jobs
