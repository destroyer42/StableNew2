"""Publish Output Library items to the review gateway (RG-120).

The source is the Output Library index (``src/app/site_library_index.py``): its own rebuildable SQLite cache. The one
exception is an image's N5 batch name, read only from the immutable snapshot of the job its embedded job id names
(``job_batch_reader``), and sent only to a gateway that groups its inbox by batch. Each item crosses the boundary as a
manifest naming its library id and SHA-256 plus media bodies
addressed by their own SHA-256; no path, file name or folder ever leaves the PC (RG-100 invariant 3). Publishing is
idempotent by SHA-256 (the manifest goes first and the gateway names the bodies it still lacks, so a body it already
holds is not sent again; an unchanged item is skipped from the ledger) and resumable (the ledger records an item only
once the gateway reports it ready).

Only a job's authoritative outputs are published: video frames and the un-smoothed clip behind a RIFE result stay on
the PC (``src/app/review_gateway_sources.py``; a file whose metadata names it ``retained_source`` included), so they
never reach phone review or Immich. While a job runs, a video with no StableNew metadata yet, or an image that could be
its frame, waits: the job may still be about to record what it is.

REVIEW-LANES LANES-H: an image that is one of a job's stage versions carries its ``stage_group`` to a gateway that
lists ``item_stage_group``, so the phone reviews the versions together; an earlier version waits until its job is over.
Items sent before that are labelled once (``label_stage_groups``), and nothing is sent again. With the owner's
"Final only" setting earlier versions are not sent, and the undecided ones already sent are withdrawn once.

Everything here is blocking file and network work for the sync worker thread, never Tk.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any, BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError

from src.app import site_library_video
from src.app.review_gateway_client import GatewayClient, GatewayConflict, GatewayRejected
from src.app.review_gateway_clip_groups import ClipGroupFacts, ClipGroupOf, earlier_members
from src.app.review_gateway_clips import INTERRUPTED, ClipBackfill, stop_when_busy
from src.app.review_gateway_origin import InputOf
from src.app.review_gateway_protocol import (
    CONTENT_TYPES,
    RUN_ID,
    ItemRef,
    MediaVariant,
    item_manifest,
    utc_text,
)
from src.app.review_gateway_scrub import Unclean, scrub_image
from src.app.review_gateway_sources import (
    RETAINED,
    SourceFilter,
    StageFacts,
    StageOf,
    may_be_unrecorded_frame,
)
from src.app.review_gateway_store import (
    EARLIER_HELD_BACK,
    EARLIER_WITHDRAW_CURSOR,
    EARLIER_WITHDRAWN,
    SyncLedger,
)
from src.app.site_library_reconcile import key_for, version_of
from src.app.site_media_files import SiteOutputError, checked_digest, inside, open_scoped
from src.app.site_output_library import LibraryItem, OutputLibrary
from src.app.site_video_playback import VIDEO_LIMIT
from src.pipeline.artifact_contract import OUTPUT_ROLE_RETAINED_SOURCE
from src.review.stage_groups import EARLIER, FINAL_ONLY
from src.state.output_routing import ARCHIVE_DIR_NAME

log = logging.getLogger(__name__)

IMAGE_LIMIT = 64 * 1024 * 1024
PREVIEW_EDGE = 1080
MOBILE_EDGE = 1280
#: The rolling backfill window; it reaches further back only to where the publisher last caught up.
BACKFILL_DAYS = 3
#: Overlap kept behind the last catch-up, for rows the index adds late.
CAUGHT_UP_MARGIN_DAYS = 1
#: Ledger key of the last catch-up. Renamed (OUTPUT-INDEX-LIMIT): a mark written while the Output index was limited
#: hid the pictures it found late, so the window reaches back to ``publish_since`` once more. The ledger keeps what
#: was sent from going again.
_CAUGHT_UP = "publish_caught_up_at_v2"
#: A row whose file was gone is looked at again after this long.
MISSING_RETRY_S = 86400
#: Longest a row that keeps failing is set aside.
MAX_DEFER_S = 600.0
#: Bound on file checks in one look for candidates, so a long run of gone files cannot hold the worker.
MAX_FILE_CHECKS = 2000
#: Rows of the Output index read at a time while looking for candidates.
WINDOW_PAGE = 256
#: A window that held no work is not read again while nothing changed (``_Quiet``); it is read whole at least this
#: often all the same.
QUIET_REREAD_S = 600.0
MISSING = "missing"
#: The one-time withdrawal of frames published earlier: ledger rows per request, and requests per pass.
WITHDRAW_PAGE = 500
WITHDRAW_PAGES = 10
#: Ledger keys of that sweep. They are renamed when the source filter excludes more (RG-170: eval outputs), so a PC
#: that already swept looks through its ledger once again (v4, BUG-CONTINUE-PUBLISH: smoothing frames, segment clips;
#: v5, OUTPUT-INDEX-FRAMES: frames sent before their clip's manifest was written; v6: of clips that wrote none).
_SWEEP_DONE = "sources_withdrawn_v6"
_SWEEP_CURSOR = "sources_withdraw_cursor_v6"
#: REVIEW-LANES: the one labelling of stage groups on items published before manifests carried them. Each image is
#: read for its metadata, so fewer pages go per pass than for the sections.
_GROUPS_LABELLED = "stage_groups_labelled"
_GROUPS_LABEL_CURSOR = "stage_groups_label_cursor"
LABEL_GROUP_PAGES = 2
#: How long an earlier stage version waits before its job is looked at again.
STAGE_HOLD_S = 15.0
HELD = "held"
#: The media types of archived files, by extension (``send_archived``).
_ARCHIVED_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}
_SKIPPED_FOLDERS = (ARCHIVE_DIR_NAME, ".stablenew-library")
_RUN_SAFE = re.compile(r"[^A-Za-z0-9._ -]+")
_SEED = re.compile(r"-?[0-9]{1,19}")
_PROMPT_EXCERPT = 240
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_CLIP_SUFFIXES = frozenset({".mp4", ".webm"})

Transcode = Callable[[BinaryIO, Path, Callable[[], bool]], bool]


@dataclass
class PublishResult:
    published: int = 0
    skipped: int = 0
    pending: int = 0


@dataclass(frozen=True)
class _Body:
    variant: MediaVariant
    data: bytes | None = None
    path: Path | None = None


class _Extra(dict[str, _Body]):
    """The bodies beside the thumbnail and the original; ``failed`` when no phone-sized clip can be made."""

    failed = False


def run_id_for(rel_path: str, created_at: datetime) -> str:
    """The output run folder when the item lives in one, else a dated group named after its top folder."""

    parts = Path(rel_path).parts[:-1]
    for part in parts:
        if RUN_ID.fullmatch(part):
            return part
    top = _RUN_SAFE.sub("_", parts[0]).strip(" .")[:64] if parts else ""
    return f"{created_at.astimezone(UTC):%Y%m%d}_000000_{top or 'output'}"


#: Top output folder (casefolded) -> the phone's review section. A folder not listed is "other".
_SECTION_OF_FOLDER = {
    "pipeline": "pipeline",
    "learning": "learning",
    "reprocess": "reprocess",
    "testing": "testing",
    "movie_clips": "video",
    "svd": "video",
    "animatediff": "video",
}


def source_of(rel_path: str, kind: str) -> str:
    """The phone's review section for an output: learning runs stay together, every other video is a movie clip,
    and an image goes by its output route. Only this category id leaves the PC."""

    parts = Path(rel_path).parts
    folder = parts[0].casefold() if len(parts) > 1 else ""
    section = _SECTION_OF_FOLDER.get(folder, "other")
    if kind == "video" and section != "learning":
        return "video"
    return section


def _display(item: LibraryItem) -> dict[str, Any]:
    prompt = " ".join(item.prompt.split())
    display: dict[str, Any] = {
        "model": item.model or "",
        "workflow": item.workflow or "",
        "prompt_excerpt": prompt[:_PROMPT_EXCERPT],
    }
    if item.seed is not None and _SEED.fullmatch(item.seed):
        display["seed"] = int(item.seed)
    return display


def encode_preview_1080(stream: BinaryIO, mime: str) -> tuple[bytes, str, int, int] | None:
    """The phone rendition: a WebP (JPEG when WebP is unavailable) with a long edge of at most 1080 px, never
    enlarged; ``None`` when the image cannot be decoded."""

    try:
        with Image.open(stream) as image:
            if image.width * image.height > site_library_video.MAX_PIXELS:
                return None
            image.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            for format_name, content_type, quality in (
                ("WEBP", "image/webp", 80),
                ("JPEG", "image/jpeg", 82),
            ):
                output = io.BytesIO()
                try:
                    rgb.save(output, format_name, quality=quality)
                except OSError:
                    continue
                return output.getvalue(), content_type, rgb.width, rgb.height
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return None
    return None


#: Drop every container, stream and chapter tag (PHONE-FAST): StableNew videos carry the workflow description and PC
#: paths there. Bit-exact, so the same file always gives the same bytes.
_NO_METADATA = ("-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact")


def ffmpeg_strip_metadata(source: BinaryIO, target: Path, cancelled: Callable[[], bool]) -> bool:
    """A copy of the video's picture and sound, not re-encoded, without any metadata; ``False`` when FFmpeg is absent
    or fails. The PC's own file is only read."""

    from src.pipeline.video import resolve_ffmpeg_executable
    from src.utils.managed_process import run_bounded

    tool = resolve_ffmpeg_executable()
    if tool is None:
        return False
    faststart = ["-movflags", "+faststart"] if target.suffix in (".mp4", ".mov") else []
    source.seek(0)
    outcome = run_bounded(
        [
            str(tool),
            *site_library_video.INPUT_OPTIONS,
            "-nostdin",
            "-i",
            "fd:",
            "-map",
            "0:V",
            "-map",
            "0:a?",
            "-c",
            "copy",
            *_NO_METADATA,
            *faststart,
            "-y",
            str(target),
        ],
        timeout_seconds=600,
        max_stdout_bytes=64 * 1024,
        max_stderr_bytes=4096,
        stdin_file=source,
        below_normal=True,
        cancel=cancelled,
        memory_limit_mb=1024,
        allow_unenforced_memory_limit=True,
    )
    return outcome.returncode == 0 and target.is_file() and target.stat().st_size > 0


def ffmpeg_mobile_transcode(source: BinaryIO, target: Path, cancelled: Callable[[], bool]) -> bool:
    """H.264/AAC MP4 at most 1280 px, low priority and bounded; ``False`` when FFmpeg is absent or fails.

    ``source`` is an already verified handle (``open_scoped``). The input is read with the same demuxer and protocol
    allow-list as the Library's poster extraction, so a crafted container cannot make FFmpeg read another file.
    """

    from src.pipeline.video import resolve_ffmpeg_executable
    from src.utils.managed_process import run_bounded

    tool = resolve_ffmpeg_executable()
    if tool is None:
        return False
    scale = (
        f"scale=w='min(iw,{MOBILE_EDGE})':h='min(ih,{MOBILE_EDGE})'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2"
    )
    source.seek(0)
    outcome = run_bounded(
        [
            str(tool),
            *site_library_video.INPUT_OPTIONS,
            "-nostdin",
            "-i",
            "fd:",
            "-map",
            "0:V:0",
            "-map",
            "0:a:0?",
            "-vf",
            scale,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            *_NO_METADATA,
            "-movflags",
            "+faststart",
            "-y",
            str(target),
        ],
        timeout_seconds=600,
        max_stdout_bytes=64 * 1024,
        max_stderr_bytes=4096,
        stdin_file=source,
        below_normal=True,
        cancel=cancelled,
        memory_limit_mb=1024,
        allow_unenforced_memory_limit=True,
    )
    return outcome.returncode == 0 and target.is_file() and target.stat().st_size > 0


BatchOf = Callable[[Path], Mapping[str, Any] | None]
#: NAME-INFO: ``(file, library item) -> info fields`` for the manifest.
InfoOf = Callable[[Path, LibraryItem], Mapping[str, Any]]


def clip_source_job(path: Path) -> str:
    """The job id a clip's run manifest names (``""`` when none or unreadable)."""

    from src.review.output_info import recorded_clip_job

    try:
        return recorded_clip_job(path)
    except (OSError, ValueError):  # lineage is extra; it must never hold publishing back
        log.debug("Review gateway publish could not read a clip's job")
        return ""


def image_source_job(path: Path) -> str:
    """The job id an image's embedded metadata names (``""`` when none or unreadable)."""

    from src.review.review_evidence import image_source_job as read

    try:
        return read(path)
    except Exception:  # noqa: BLE001 - lineage is extra; it must never hold publishing back
        log.debug("Review gateway publish could not read an item's job")
        return ""


def job_info_reader(repository: Any, identity: Callable[[Any], Mapping[str, Any] | None]) -> InfoOf:
    """NAME-INFO: what "More info" shows for a library item (``src/review/output_info.py``), read only."""

    from src.review.output_info import OutputDescriber

    describer = OutputDescriber(repository, batch_identity=identity)

    def read(path: Path, item: LibraryItem) -> Mapping[str, Any]:
        info = describer.describe(
            path,
            kind=item.kind,
            made_at=datetime.fromtimestamp(item.effective_time / 1_000_000, UTC),
            model=item.model or "",
            workflow=item.workflow or "",
            seed=item.seed,
        )
        # The name only, for Immich; the manifest keeps it only when it follows the descriptive scheme.
        return {**info, "file_name": path.name}

    return read


def job_batch_reader(
    repository: Any,
    identity: Callable[[Any], Mapping[str, Any] | None],
    *,
    job_id_of: Callable[[Path], str] | None = None,
) -> BatchOf:
    """The named batch of the job that wrote a picture or clip (``provenance.metadata.batch``), for inbox grouping.

    The job is named by the image's own embedded job id, or a clip's run manifest, and read from the job repository's
    immutable snapshot (read only); ``identity`` is N5's ``batch_identity``, injected so this module stays free of
    controller imports. A batch without a name (a desktop Video Workflow or retry batch shares the key) is no batch
    here; N5 image batches and the phone's clip variants (PHONE-CONTROL P4) are named. Any failure is ``None``: the
    item is then grouped by its run folder.
    """

    def read(path: Path) -> Mapping[str, Any] | None:
        from src.review.output_info import recorded_clip_job
        from src.review.review_evidence import image_source_job
        from src.review.review_lineage import batch_of_job_reader, phone_batch_of_job_reader

        suffix = path.suffix.lower()
        if suffix not in _IMAGE_SUFFIXES | _CLIP_SUFFIXES:
            return None
        try:
            clip = suffix in _CLIP_SUFFIXES
            job_id = (job_id_of or (recorded_clip_job if clip else image_source_job))(path)
            # PB-3b: a batched Tweak prompt names its own group, ahead of any batch the source picture carried.
            phone = phone_batch_of_job_reader(repository)(job_id) if job_id else None
            if phone is not None:
                return {"batch_id": phone[0], "name": phone[1], "cell": {}}
            batch = batch_of_job_reader(repository, identity)(job_id) if job_id else None
        except Exception:  # noqa: BLE001 - grouping is display only; it must never hold publishing back
            log.debug("Review gateway publish could not read an item's batch")
            return None
        if batch is None or not isinstance(batch.get("name"), str):
            return None
        listed = batch.get("cell")
        cell: Mapping[str, Any] = listed if isinstance(listed, Mapping) else {}
        named = {"pack": cell.get("pack_name"), "model": cell.get("model")}
        return {
            "batch_id": batch.get("batch_id"),
            "name": batch["name"],
            "cell": {key: value for key, value in named.items() if value is not None},
        }

    return read


@dataclass
class _Quiet:
    """The window was read whole, and every row in it was looked at. Until the index is rebuilt or a ledger row is
    deleted, only these can be work: a row whose daily retry or whose deferral has fallen due since, a row the index
    has written since (``LibraryIndex.changed_since``), and ``work``. A new artifact is one row to read, not the
    window (some hundred thousand rows) again.
    """

    index: tuple[str, int]  # the index's epoch and revision, taken before its rows were read
    deletions: str  # ``SyncLedger.published_deletions``
    since: int  # the window's start
    read_at: float  # monotonic time of the last whole read
    retried_to: str  # rows marked missing up to this moment have been looked at again
    set_aside: dict[
        str, int
    ]  # rows with work to do that were passed over as deferred: key -> index time
    #: Rows the last look offered, or read and did not get to: looked at again.
    work: frozenset[str] = frozenset()

    def holds(self, index: tuple[str, int], deletions: str, since: int, now: float) -> bool:
        # The same index (its epoch): its revision moving on is read from the change log, not a reason to start over.
        return (
            self.index[0] == index[0]
            and self.deletions == deletions
            and since >= self.since  # a window that reaches further back has rows not looked at
            and now - self.read_at < QUIET_REREAD_S
        )


class GatewayPublisher:
    def __init__(
        self,
        library: OutputLibrary,
        ledger: SyncLedger,
        *,
        transcode: Transcode | None = ffmpeg_mobile_transcode,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        batch_of: BatchOf | None = None,
        input_of: InputOf | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        strip: Transcode = ffmpeg_strip_metadata,
        info_of: InfoOf | None = None,
        stage_of: StageOf | None = None,
        clip_group_of: ClipGroupOf | None = None,
    ) -> None:
        self._library = library
        self._clip_group_of = clip_group_of
        self._ledger = ledger
        self._transcode = transcode
        self._clips = ClipBackfill(ledger, monotonic)
        self._now = now
        self._batch_of = batch_of
        self._info_of = info_of
        self._stage_of = stage_of
        self._input_of = input_of
        self._sources = SourceFilter(library.root)
        self._monotonic = monotonic
        self._strip = strip
        #: key -> (index version, failures, not before): rows set aside so they never keep older rows waiting.
        self._deferred: dict[str, tuple[str, int, float]] = {}
        self._quiet: _Quiet | None = None
        #: The keys of the rows the last ``_due_pages`` read (the look that is under way fills it).
        self._fetched: set[str] = set()

    def _batch(self, client: GatewayClient, path: Path) -> Mapping[str, Any] | None:
        """The item's batch, only for a gateway that groups by it (an older one's schema refuses the field)."""

        if self._batch_of is None or "item_batch" not in client.features:
            return None
        try:
            return self._batch_of(path)
        except Exception:  # noqa: BLE001 - grouping is display only; it must never hold publishing back
            log.debug("Review gateway publish could not read an item's batch")
            return None

    def _info(
        self, client: GatewayClient, path: Path, item: LibraryItem
    ) -> Mapping[str, Any] | None:
        """The item's "More info", only for a gateway that takes it (an older one's schema refuses the field)."""

        if self._info_of is None or "item_info" not in client.features:
            return None
        try:
            info = dict(self._info_of(path, item))
        except Exception:  # noqa: BLE001 - display only; it must never hold publishing back
            log.debug("Review gateway publish could not describe an item")
            return None
        # A gateway that knows ``info`` but not the file name would refuse the whole manifest.
        if "item_file_name" not in client.features:
            info.pop("file_name", None)
        if "rework_settings" not in client.features:  # PHONE-REWORK-KNOBS, likewise
            info.pop("phone_settings", None)
        if "clip_helpers" not in client.features:  # PHONE-HELPERS, likewise
            info.pop("helpers", None)
        if "clip_source" not in client.features:  # CLIP-REVIEW CR-2, likewise
            info.pop("source_image", None)
        if "item_sound" not in client.features:  # AUDIO-DO-NOW, likewise
            info.pop("has_sound", None)
        return info

    def _clip_group(
        self, client: GatewayClient, item: LibraryItem, path: Path
    ) -> ClipGroupFacts | None:
        """CLIP-REVIEW CR-3: the variants this clip is one of, only for a gateway that takes them."""

        if (
            self._clip_group_of is None
            or item.kind != "video"
            or "clip_groups" not in client.features
        ):
            return None
        try:
            return self._clip_group_of(path)
        except Exception:  # noqa: BLE001 - grouping is display only; it must never hold publishing back
            log.debug("Review gateway publish could not read a clip's variants")
            return None

    def _join_earlier(self, client: GatewayClient, facts: ClipGroupFacts) -> None:
        """Put the members already published into the group this clip has just joined. Best effort: the next member
        to publish tries again, and the clip itself is already on the gateway."""

        try:
            earlier = earlier_members(facts, self.root, self._ledger.published)
            if earlier and "item_source" in client.features:
                client.label_items(
                    [(library_id, source_of(rel, "video")) for library_id, rel, _body in earlier],
                    clip_groups={library_id: body for library_id, _rel, body in earlier},
                )
        except Exception:  # noqa: BLE001 - grouping is display only; it must never hold publishing back
            log.debug("Review gateway publish could not join earlier variants")

    def _stage(self, path: Path) -> StageFacts | None:
        """REVIEW-LANES: the image's place in its job's stage group (``None`` when in none or unreadable)."""

        if self._stage_of is None:
            return None
        try:
            return self._stage_of(path)
        except Exception:  # noqa: BLE001 - grouping is display only; it must never hold publishing back
            log.debug("Review gateway publish could not read an item's stage group")
            return None

    def _parent(self, key: str, item: LibraryItem, path: Path) -> tuple[str, str] | None:
        """The original a phone rework made this image from, recorded in the ledger as its lineage; named as the
        gateway knows it, which is by the bytes that were sent."""

        if item.kind not in ("image", "video") or not self._ledger.has_rework():
            return None
        # PHONE-AGAIN-TAKES-2: a remade take is a clip; its job is the run manifest's, as for the clip's own batch.
        job = image_source_job(path) if item.kind == "image" else clip_source_job(path)
        original = self._ledger.rework_original(job)
        if original is None or original[0] == key:
            return None
        self._ledger.remember_result(key, *original)
        library_id, file_sha = original
        sent = self._ledger.published(library_id)
        if sent is not None and self._ledger.file_digest(library_id, sent["sha256"]) == file_sha:
            return library_id, str(sent["sha256"])
        return original

    def _made_from(self, key: str, input_path: str) -> tuple[str, str] | None:
        """The Output Library item an input image is, matched by the SHA-256 of its bytes: ``(library_id, sha256 as
        the gateway knows it)``. A file that is gone is matched by where it was."""

        if not input_path:
            return None
        source = Path(os.path.abspath(input_path))
        try:
            rel = source.relative_to(self.root).as_posix()
        except ValueError:
            rel = ""
        known = None
        try:
            if source.is_file():
                with source.open("rb") as stream:
                    digest = checked_digest(stream, size_limit=IMAGE_LIMIT)
                known = self._ledger.sent_image(digest)
                # In the library but not sent (yet): the gateway shows it once it has it.
                if known is None and rel and self._library.store.get(key_for(rel)) is not None:
                    known = key_for(rel), digest
            elif rel and (row := self._ledger.published(key_for(rel))) is not None:
                known = key_for(rel), str(row["sha256"])
        except (OSError, SiteOutputError):
            log.debug("Review gateway publish could not match an input image")
        return known if known is not None and known[0] != key else None

    def _input(
        self, client: GatewayClient, key: str, item: LibraryItem, path: Path
    ) -> tuple[ItemRef | None, bool]:
        """``(the item an image was made from, whether it had an input that cannot be found)``."""

        if self._input_of is None or item.kind != "image" or "item_input" not in client.features:
            return None, False
        input_path = self._input_of(path)
        if input_path is None:
            return None, False
        found = self._made_from(key, input_path)
        return (ItemRef(*found), False) if found else (None, True)

    def prioritize(self, paths: Iterable[str]) -> int:
        """VIDEO-INDEX-LIVE: have the Output index probe a finished job's outputs while the next job runs."""

        return self._library.prioritize(paths)

    @property
    def root(self) -> Path:
        return self._library.root

    def publish_since(self) -> int:
        """The oldest moment ever published, in microseconds; fixed the first time the worker publishes."""

        stored = self._ledger.get_meta("publish_since")
        if stored.isdigit():
            return int(stored)
        since = int((self._now().timestamp() - BACKFILL_DAYS * 86400) * 1_000_000)
        self._ledger.set_meta({"publish_since": str(since)})
        return since

    def _microseconds(self, **ago: float) -> int:
        return int((self._now() - timedelta(**ago)).timestamp() * 1_000_000)

    def window_start(self) -> int:
        """Where a look begins: the rolling window, or earlier while a backlog since the last catch-up remains."""

        floor = self.publish_since()
        stored = self._ledger.get_meta(_CAUGHT_UP)
        if not stored.isdigit():
            return floor
        caught_up = int(stored) - CAUGHT_UP_MARGIN_DAYS * 86400 * 1_000_000
        return max(floor, min(self._microseconds(days=BACKFILL_DAYS), caught_up))

    def candidates(
        self, limit: int, *, newer_than: int | None = None
    ) -> list[tuple[str, LibraryItem]]:
        """Up to ``limit`` unpublished (or changed) index rows, newest first.

        Rows set aside after a failure are passed over, and rows whose file is gone are recorded as ``missing``, so
        neither keeps the rows behind them waiting. ``newer_than`` (microseconds) looks only at fresh rows. After a
        look that read the whole window and found nothing, the next ones read only what can have become work
        (``_Quiet``): the window holds some hundred thousand rows, and reading it every few seconds held up Tk.
        """

        self._library.start()
        since = self.window_start() if newer_than is None else newer_than
        now = self._monotonic()
        # Both taken before any row is read, so that what changes meanwhile is looked at next time.
        index, deletions = self._index_revision(), self._ledger.published_deletions()
        retried_to = utc_text(self._now() - timedelta(seconds=MISSING_RETRY_S))
        quiet = self._quiet if newer_than is None else None
        written: set[str] = set()
        if quiet is not None and not quiet.holds(index, deletions, since, now):
            quiet = None
        if quiet is not None and quiet.index != index:
            # Artifacts were written since: read those rows, not the window. A revision not in the change log (it was
            # forgotten, or written by another process) cannot be answered, so the window is read.
            changes = self._library.store.changed_since(quiet.index[0], quiet.index[1], index[1])
            if changes is None:
                quiet = None
            else:
                written = changes
        found: list[tuple[str, LibraryItem]] = []
        checks = 0
        waiting = False
        set_aside: dict[str, int] = {}
        due: set[str] = set()
        fetched: set[str] = set()
        examined: set[str] = set()
        if quiet is None:
            pages = self._window_pages(since)
        else:
            due = set(self._ledger.missing_marked_between(quiet.retried_to, retried_to))
            due |= written | quiet.work
            for key, stamp in quiet.set_aside.items():
                if stamp < since:
                    continue  # it has left the window
                deferred = self._deferred.get(key)
                if deferred is None or now >= deferred[2]:
                    due.add(key)
                else:
                    set_aside[key] = stamp
                    waiting = waiting or deferred[1] < 5
            self._fetched = fetched
            pages = self._due_pages(due, since)
        for rows in pages:
            known_rows = self._ledger.published_many([str(row["key"]) for row in rows])
            gone: list[tuple[str, str, str, str]] = []
            for row in rows:
                key, version = str(row["key"]), str(row["version"])
                examined.add(key)
                known = known_rows.get(key)
                if known is not None and known["version"] == version and not self._retry(known):
                    continue
                if self._unrecorded(known, str(row["path"])):
                    continue  # a pass's temporary file: nothing to publish, and no ledger row for it, gone or not
                deferred = self._deferred.get(key)
                if deferred is not None and deferred[0] == version and now < deferred[2]:
                    # A row that has only just started failing still counts as work to do.
                    waiting = waiting or deferred[1] < 5
                    set_aside[key] = int(row["timestamp"])
                    continue
                item = LibraryItem.from_row(row)
                checks += 1
                if os.path.lexists(self.root / item.path) or not self.root.is_dir():
                    found.append((key, item))
                elif known is not None and known["state"] == "published":
                    # A published row stays as it is: phone decisions are resolved through it.
                    self.defer(key, version, MAX_DEFER_S)
                    set_aside[key] = int(row["timestamp"])
                else:
                    gone.append((key, version, item.path, item.kind))
                if len(found) >= limit or checks >= MAX_FILE_CHECKS:
                    break
            if gone:
                self._ledger.mark_missing(gone, utc_text(self._now()))
            if len(found) >= limit or checks >= MAX_FILE_CHECKS:
                break
        nothing_left = not found and checks < MAX_FILE_CHECKS
        if newer_than is None:
            stopped = len(found) >= limit or checks >= MAX_FILE_CHECKS
            if not stopped or quiet is not None:
                # Everything in the window was looked at (or, from a quiet state, everything that could be work, bar
                # the rows read but not got to): what was offered, and what was not got to, is looked at again.
                work = frozenset({key for key, _item in found} | (fetched - examined))
                self._quiet = _Quiet(
                    index,
                    deletions,
                    since,
                    now if quiet is None else quiet.read_at,
                    retried_to,
                    set_aside,
                    work,
                )
            else:
                self._quiet = None
            if nothing_left and not waiting:
                self._note_caught_up(since)
        return found

    def _index_revision(self) -> tuple[str, int]:
        """Changes with every write of an index row, and when the index is rebuilt."""

        with self._library.store.connection() as db:
            row = db.execute("SELECT epoch, revision FROM status").fetchone()
        return str(row[0]), int(row[1])

    def _window_pages(self, since: int) -> Iterator[list[sqlite3.Row]]:
        """The window's rows, newest first. Each page starts after the last row of the one before: an ``OFFSET``
        read every earlier row again for each page."""

        select = "SELECT key, version, timestamp, path, body FROM media WHERE enriched = 1 AND timestamp >= ?1"
        order = f" ORDER BY timestamp DESC, key LIMIT {WINDOW_PAGE}"
        query = select + order
        values: tuple[object, ...] = (since,)
        while True:
            with self._library.store.connection() as db:
                rows = list(db.execute(query, values))
            if not rows:
                return
            yield rows
            query = select + " AND timestamp <= ?2 AND (timestamp < ?2 OR key > ?3)" + order
            values = (since, rows[-1]["timestamp"], rows[-1]["key"])

    def _due_pages(self, keys: set[str], since: int) -> Iterator[list[sqlite3.Row]]:
        """The window's rows among ``keys``, in the window's order, each found by its key (``+`` and ``CROSS JOIN``
        keep SQLite from walking the whole window to find them)."""

        if not keys:
            return
        with self._library.store.connection() as db:
            rows = list(
                db.execute(
                    "SELECT media.key, media.version, media.timestamp, media.path, media.body"
                    " FROM json_each(?) AS wanted CROSS JOIN media ON media.key = wanted.value"
                    " WHERE +media.enriched = 1 AND +media.timestamp >= ?"
                    " ORDER BY +media.timestamp DESC, media.key",
                    (json.dumps(sorted(keys)), since),
                )
            )
        self._fetched.update(str(row["key"]) for row in rows)
        for offset in range(0, len(rows), WINDOW_PAGE):
            yield rows[offset : offset + WINDOW_PAGE]

    def _retry(self, known: sqlite3.Row) -> bool:
        if known["state"] != MISSING:
            return False
        age = self._now() - datetime.fromisoformat(str(known["at"]).replace("Z", "+00:00"))
        return age >= timedelta(seconds=MISSING_RETRY_S)

    def _note_caught_up(self, since: int) -> None:
        """Move the window on, unless a limited index may still find older files, or rows in it are unread. Videos
        are read when the queue is idle, so they count only until the first catch-up: the window then reaches back."""

        first = not self._ledger.get_meta(_CAUGHT_UP).isdigit()
        images = "" if first else " AND kind = 'image'"
        with self._library.store.connection() as db:
            limited = db.execute("SELECT limited FROM status").fetchone()[0]
            unread = db.execute(
                f"SELECT 1 FROM media WHERE enriched = 0{images} AND timestamp >= ? LIMIT 1",
                (since,),
            ).fetchone()
        if not limited and unread is None:
            self._ledger.set_meta({_CAUGHT_UP: str(self._microseconds())})

    def defer(self, key: str, version: str, seconds: float | None = None) -> None:
        """Pass this row over for a while: ``seconds``, or longer each time it fails again."""

        previous = self._deferred.get(key)
        failures = previous[1] + 1 if previous is not None and previous[0] == version else 1
        if seconds is None:
            seconds = min(MAX_DEFER_S, 2.0 ** min(failures - 1, 10))
        self._deferred[key] = (version, failures, self._monotonic() + seconds)

    def withdraw_unpublishable(self, client: GatewayClient, cancel: Event) -> None:
        """Once per ledger: ask the gateway to stop showing eval outputs, frames, un-smoothed clips and working files
        published earlier.

        Kept in steps, so a stop or an unreachable gateway resumes where it was.
        """

        if "item_withdraw" not in client.features or not self.root.is_dir():
            return
        if self._ledger.get_meta(_SWEEP_DONE) == "done":
            return
        cursor = int(self._ledger.get_meta(_SWEEP_CURSOR) or 0)
        for _ in range(WITHDRAW_PAGES):
            if cancel.is_set():
                return
            rows = self._ledger.published_after(cursor, WITHDRAW_PAGE)
            if not rows:
                self._ledger.set_meta({_SWEEP_DONE: "done"})
                return
            unwanted = [
                str(row["library_id"])
                for row in rows
                if self._sources.exclusion_of(str(row["rel_path"]), str(row["kind"]))
            ]
            if unwanted and not client.withdraw_items(unwanted):
                log.info("Review gateway did not accept the withdrawal of earlier items")
                return
            cursor = int(rows[-1]["rowid"])
            self._ledger.set_meta({_SWEEP_CURSOR: str(cursor)})

    def label_published(self, client: GatewayClient, cancel: Event) -> None:
        """Once per ledger: tell the gateway the sections of items published before it kept them. Resumes like
        ``withdraw_unpublishable``."""

        if "item_source" not in client.features:
            return
        if self._ledger.get_meta("sections_labelled") == "done":
            return
        cursor = int(self._ledger.get_meta("sections_label_cursor") or 0)
        for _ in range(WITHDRAW_PAGES):
            if cancel.is_set():
                return
            rows = self._ledger.published_after(cursor, WITHDRAW_PAGE)
            if not rows:
                self._ledger.set_meta({"sections_labelled": "done"})
                return
            named = [
                (str(row["library_id"]), source_of(str(row["rel_path"]), str(row["kind"])))
                for row in rows
            ]
            if not client.label_items(named):
                log.info("Review gateway did not accept the sections of earlier items")
                return
            cursor = int(rows[-1]["rowid"])
            self._ledger.set_meta({"sections_label_cursor": str(cursor)})

    def label_stage_groups(self, client: GatewayClient, cancel: Event) -> None:
        """REVIEW-LANES: once per ledger, tell the gateway the stage groups of images published before manifests
        carried them, through the sections route. Nothing is published again. Resumes like ``label_published``."""

        features = client.features
        if self._stage_of is None or not {"item_stage_group", "item_source"} <= features:
            return
        if self._ledger.get_meta(_GROUPS_LABELLED) == "done":
            return
        cursor = int(self._ledger.get_meta(_GROUPS_LABEL_CURSOR) or 0)
        for _ in range(LABEL_GROUP_PAGES):
            if cancel.is_set():
                return
            rows = self._ledger.published_after(cursor, WITHDRAW_PAGE)
            if not rows:
                self._ledger.set_meta({_GROUPS_LABELLED: "done"})
                return
            named: list[tuple[str, str]] = []
            groups: dict[str, Mapping[str, Any]] = {}
            for row in rows:
                if cancel.is_set():
                    return
                rel_path, kind = str(row["rel_path"]), str(row["kind"])
                if kind != "image" or not rel_path:
                    continue
                facts = self._stage(self.root / rel_path)
                if facts is None or not facts.grouped or facts.wait:
                    continue
                library_id = str(row["library_id"])
                self._ledger.set_stage_member(library_id, facts.member)
                named.append((library_id, source_of(rel_path, kind)))
                groups[library_id] = facts.member.manifest()
            if named and not client.label_items(named, groups):
                log.info("Review gateway did not accept the stage groups of earlier items")
                return
            cursor = int(rows[-1]["rowid"])
            self._ledger.set_meta({_GROUPS_LABEL_CURSOR: str(cursor)})

    def withdraw_earlier_versions(self, client: GatewayClient, cancel: Event) -> None:
        """REVIEW-LANES "Final only": once after it is turned on, ask the gateway to stop showing the earlier stage
        versions sent so far. Not a decision: the gateway leaves an item with a decision or a waiting request as it
        is, and the files stay on the PC."""

        if self._ledger.stage_versions() != FINAL_ONLY or "item_withdraw" not in client.features:
            return
        if self._ledger.get_meta(EARLIER_WITHDRAWN) == "done":
            return
        cursor = int(self._ledger.get_meta(EARLIER_WITHDRAW_CURSOR) or 0)
        for _ in range(WITHDRAW_PAGES):
            if cancel.is_set():
                return
            rows = self._ledger.published_earlier_versions(cursor, WITHDRAW_PAGE)
            if not rows:
                self._ledger.set_meta({EARLIER_WITHDRAWN: "done"})
                return
            if not client.withdraw_items([str(row["library_id"]) for row in rows]):
                log.info("Review gateway did not accept the withdrawal of earlier stage versions")
                return
            cursor = int(rows[-1]["rowid"])
            self._ledger.set_meta({EARLIER_WITHDRAW_CURSOR: str(cursor)})

    def publish(
        self,
        client: GatewayClient,
        *,
        limit: int,
        cancel: Event,
        allow_transcode: Callable[[], bool] = lambda: True,
        hold_unlabelled_video: bool = False,
        newer_than: int | None = None,
    ) -> PublishResult:
        """``hold_unlabelled_video`` (a job is running) leaves a video without StableNew metadata, and an image that
        could be its frame, pending."""

        result = PublishResult()
        rows = (
            self.candidates(limit)
            if newer_than is None
            else self.candidates(limit, newer_than=newer_than)
        )
        for key, item in rows:
            if cancel.is_set():
                break
            version = json.dumps(list(item.version))
            if hold_unlabelled_video and (
                (item.kind == "video" and item.provenance == "unknown")
                or (
                    may_be_unrecorded_frame(item, self._microseconds())
                    # A frame its manifest already records is marked as one now, not held again.
                    and not self._sources.exclusion(item)
                )
            ):
                result.pending += 1
                self.defer(key, version, 10.0)
                continue
            try:
                state = self._publish_one(client, key, item, cancel, allow_transcode)
            except (GatewayConflict, GatewayRejected):
                result.pending += 1
                self.defer(key, version)
                continue
            except (SiteOutputError, OSError):
                log.debug("Review gateway publish deferred an item that changed or is unreadable")
                result.pending += 1
                self.defer(key, version)
                continue
            if state == "published":
                result.published += 1
            elif state == HELD:  # an earlier stage version while its job runs
                result.pending += 1
                self.defer(key, version, STAGE_HOLD_S)
            elif state == "pending":
                result.pending += 1
                if not cancel.is_set():
                    self.defer(key, version)
            else:
                result.skipped += 1
        if newer_than is None and not hold_unlabelled_video and len(rows) < limit:
            self._add_renditions(client, limit - len(rows), cancel, result)
            self._add_inputs(client, limit - len(rows), cancel, result)
            self._add_clip_versions(client, limit - len(rows), cancel, allow_transcode, result)
        return result

    def _add_clip_versions(
        self,
        client: GatewayClient,
        limit: int,
        cancel: Event,
        allow_transcode: Callable[[], bool],
        result: PublishResult,
    ) -> None:
        """PHONE-UX-26A: clips published without a phone-sized version are sent again, while no job runs."""

        if self._transcode is None:
            return

        def send(key: str, item: LibraryItem) -> str:
            return self._publish_one(client, key, item, cancel, allow_transcode, clip_only=True)

        result.published += self._clips.run(
            limit, cancel, allow_transcode, self._unchanged_item, send
        )

    def _add_inputs(
        self, client: GatewayClient, limit: int, cancel: Event, result: PublishResult
    ) -> None:
        """Images published before inputs were linked: those made from one are sent again, a few at a time when
        idle, so the gateway can show them side by side."""

        if self._input_of is None or "item_input" not in client.features:
            return
        for key in self._ledger.without_input_check(limit):
            if cancel.is_set():
                return
            item = self._unchanged_item(key)
            if item is None or self._input_of(self.root / item.path) is None:
                self._ledger.set_input_checked(key)
                continue
            try:
                state = self._publish_one(client, key, item, cancel, lambda: False)
            except (GatewayConflict, GatewayRejected, SiteOutputError, OSError):
                self._ledger.set_input_checked(key)  # it stays as published, shown alone
                continue
            if state == "published":
                result.published += 1
            elif state == EARLIER_HELD_BACK:
                self._ledger.set_input_checked(key)  # "Final only": it is not sent again

    def _unchanged_item(self, key: str) -> LibraryItem | None:
        """The library item behind a published row, while it is still the file that was sent and may be sent."""

        with self._library.store.connection() as db:
            row = db.execute(
                "SELECT body, version FROM media WHERE key = ? AND enriched = 1", (key,)
            ).fetchone()
        known = self._ledger.published(key)
        item = LibraryItem.from_row(row) if row is not None else None
        if (
            item is None
            or known is None
            or known["version"] != row["version"]
            or not os.path.lexists(self.root / item.path)
            or self._sources.exclusion(item)
        ):
            return None
        return item

    def _add_renditions(
        self, client: GatewayClient, limit: int, cancel: Event, result: PublishResult
    ) -> None:
        """Images published before every image had a phone rendition are sent again, a few at a time when idle.

        Only ever adds: a row that is gone, changed or now excluded is marked done and stays as it was.
        """

        for key in self._ledger.without_rendition(limit):
            if cancel.is_set():
                return
            item = self._unchanged_item(key)
            if item is None:
                self._ledger.set_rendition(key)
                continue
            try:
                state = self._publish_one(client, key, item, cancel, lambda: False)
            except (GatewayConflict, GatewayRejected, SiteOutputError, OSError):
                self._ledger.set_rendition(
                    key
                )  # it stays as published; the phone shows the original
                continue
            if state == "published":
                result.published += 1
            elif state == EARLIER_HELD_BACK:
                self._ledger.set_rendition(key)  # "Final only": it is not sent again

    def _has_clip_copy(self, key: str, item: LibraryItem, digest: str) -> bool:
        return item.kind == "video" and self._ledger.clip_copy(key, digest) is not None

    def _name_clip_copy(self, key: str, item: LibraryItem, digest: str, extra: _Extra) -> bool:
        """PHONE-UX-26: name the version already made from these bytes (with nothing to upload). ``True`` when these
        bytes were dealt with before."""

        copy = self._ledger.clip_copy(key, digest) if item.kind == "video" else None
        if copy is not None and copy[0]:
            extra["mobile_video"] = _Body(MediaVariant(copy[0], copy[1], "video/mp4"))
        return copy is not None

    def _record_clip(self, key: str, digest: str, extra: _Extra, reused: bool) -> None:
        made = extra.get("mobile_video")
        if made is None and not extra.failed and not reused:
            self._ledger.clear_rendition(
                key
            )  # changed bytes, sent while a job ran: filled in later
            return
        self._ledger.set_clip_copy(
            key,
            digest,
            made.variant.sha256 if made else "",
            made.variant.size if made else 0,
        )
        self._ledger.set_rendition(key)  # a failed one is not tried again

    def _upload_missing(
        self,
        client: GatewayClient,
        key: str,
        bodies: Mapping[str, _Body],
        missing: Collection[str],
        cancel: Event,
    ) -> bool:
        for body in bodies.values():
            if cancel.is_set():
                return False
            if body.variant.sha256 not in missing:
                continue
            if body.data is None and body.path is None:
                self._ledger.clear_rendition(
                    key
                )  # the gateway lost a remembered version: make it again
                return False
            self._send(client, body)
        return True

    def _unrecorded(self, known: sqlite3.Row | None, path: str) -> bool:
        """A file in a pass's temporary folder (``is_temporary_path``) that is not on the phone is not recorded: its
        row would be one more of the tens of thousands a day that the ledger holds for frames that are gone."""

        return self._sources.is_temporary(path) and (known is None or known["state"] != "published")

    def _skip(self, key: str, item: LibraryItem, state: str) -> str:
        known = self._ledger.published(key)
        if known is not None and known["state"] == "published":
            self.defer(key, json.dumps(list(item.version)), MAX_DEFER_S)
            return state  # already on the phone: its row still resolves the owner's decisions
        self._ledger.mark_published(
            key,
            json.dumps(list(item.version)),
            item.path,
            "",
            item.kind,
            state,
            utc_text(self._now()),
        )
        return state

    def _publish_one(
        self,
        client: GatewayClient,
        key: str,
        item: LibraryItem,
        cancel: Event,
        allow_transcode: Callable[[], bool],
        *,
        clip_only: bool = False,
    ) -> str:
        """``clip_only``: a clip already sent goes again only to add its phone-sized version."""

        folder = Path(item.path).parts[0] if Path(item.path).parts else ""
        if folder in _SKIPPED_FOLDERS or item.kind not in ("image", "video"):
            return self._skip(key, item, "skipped")
        if item.role == OUTPUT_ROLE_RETAINED_SOURCE:
            return self._skip(key, item, RETAINED)
        if self._unrecorded(self._ledger.published(key), item.path):
            return "temporary"
        excluded = self._sources.exclusion(item)
        if excluded:
            return self._skip(key, item, excluded)
        if item.mime not in CONTENT_TYPES:
            return self._skip(key, item, "unsupported")
        size = item.version[2]
        limit = IMAGE_LIMIT if item.kind == "image" else VIDEO_LIMIT
        if not 0 < size <= limit:
            return self._skip(key, item, "too_large")
        path = self._library.path_for(item)
        facts = self._stage(path) if item.kind == "image" else None
        if facts is not None and facts.wait:
            return HELD
        member = facts.member if facts is not None and facts.grouped else None
        if (
            member is not None
            and member.role == EARLIER
            and self._ledger.stage_versions() == FINAL_ONLY
        ):
            return self._skip(key, item, EARLIER_HELD_BACK)
        version = json.dumps(list(item.version))
        known = self._ledger.published(key)
        digest = str(known["sha256"]) if known is not None and known["version"] == version else ""
        if digest:
            digest = self._ledger.file_digest(key, digest)
        if not digest:
            with open_scoped(self.root, path) as stream:
                digest = checked_digest(stream, size_limit=limit)
        thumb = self._library.grid_preview(item, cancel=cancel)
        if thumb is None or not thumb.ready or thumb.mime not in CONTENT_TYPES:
            return "pending"
        clip_facts = self._clip_group(client, item, path)
        # An image already sent as it is stays that item: a second copy of it would be a second item.
        as_before = (
            item.kind == "image"
            and known is not None
            and known["state"] == "published"
            and known["version"] == version
            and known["sha256"] == digest
        )
        with (
            self._original(item, path, digest, size, cancel, as_before) as original,
            self._extra_bodies(
                item,
                path,
                cancel,
                allow_transcode,
                # Other bytes than were sent would be a second item on the gateway.
                wanted=original is not None
                and not (clip_only and known and original.variant.sha256 != known["sha256"])
                and not self._has_clip_copy(key, item, original.variant.sha256),
            ) as extra,
        ):
            if original is None:
                return "pending"  # a video that cannot be stripped never leaves the PC
            reused = self._name_clip_copy(key, item, original.variant.sha256, extra)
            if clip_only and "mobile_video" not in extra:
                if known and original.variant.sha256 != known["sha256"]:
                    return "other_bytes"
                return "failed" if extra.failed else INTERRUPTED
            file_digest = digest
            digest = original.variant.sha256
            bodies: dict[str, _Body] = {
                "thumb_320": _Body(
                    MediaVariant(
                        hashlib.sha256(thumb.data).hexdigest(), len(thumb.data), thumb.mime
                    ),
                    data=thumb.data,
                ),
                "original": original,
                **extra,
            }
            created = datetime.fromtimestamp(item.effective_time / 1_000_000, UTC)
            parent = self._parent(key, item, path)
            # A phone rework already names its original; anything else may name the input it was made from.
            made_from, missing_input = (
                (None, False) if parent else self._input(client, key, item, path)
            )
            manifest = item_manifest(
                item=ItemRef(key, digest),
                kind=item.kind,
                run_id=run_id_for(item.path, created),
                created_at=created,
                media={name: body.variant for name, body in bodies.items()},
                duration_s=item.duration,
                display=_display(item),
                batch=self._batch(client, path),
                # Only for a gateway that takes it: an older one's schema refuses the field.
                parent=ItemRef(*parent) if parent and "item_parent" in client.features else None,
                source=source_of(item.path, item.kind) if "item_source" in client.features else "",
                made_from=made_from,
                made_from_missing=missing_input,
                info=self._info(client, path, item),
                # REVIEW-LANES: only for a gateway that groups them; an older one's schema refuses the field.
                stage_group=(
                    member.manifest()
                    if member is not None and "item_stage_group" in client.features
                    else None
                ),
                # CLIP-REVIEW CR-3: likewise, only for a gateway that lists clip_groups.
                clip_group=clip_facts.manifest() if clip_facts is not None else None,
            )
            # The file must still be the bytes the manifest names when the gateway records it.
            self._library.path_for(item)
            state, missing = client.post_manifest(manifest)
            if state == "incomplete":
                if not self._upload_missing(client, key, bodies, missing, cancel):
                    return "pending"
                state, _missing = client.post_manifest(manifest)
            if state not in ("ready", "purged"):
                return "pending"
        if digest != file_digest:
            self._ledger.set_public_digest(key, digest, file_digest)
        self._ledger.mark_published(
            key, version, item.path, digest, item.kind, "published", utc_text(self._now())
        )
        if item.kind == "image":
            self._ledger.set_stage_member(key, member)
            self._ledger.set_rendition(key)
            if "item_input" in client.features:
                self._ledger.set_input_checked(key)
        else:
            self._record_clip(key, digest, extra, reused)
        if clip_facts is not None:
            self._join_earlier(client, clip_facts)
        return "published"

    def send_archived(
        self,
        client: GatewayClient,
        ref: tuple[str, str],
        file_digest: str,
        path: Path,
        cancel: Event,
    ) -> bool:
        """DELETE-OWN-LANE: send a deleted item's media again from the archive, under the id and SHA-256 the gateway
        knows it by. ``True`` once the gateway has it. The gateway keeps what it knew about the item, so the manifest
        says no more than it must; a clip goes without its phone-sized version (the phone then plays the original)."""

        path = inside(self.root, path)
        info = path.stat()
        mime = _ARCHIVED_TYPES.get(path.suffix.lower(), "")
        kind = mime.partition("/")[0]
        if not mime or not 0 < info.st_size <= (IMAGE_LIMIT if kind == "image" else VIDEO_LIMIT):
            return False
        item = LibraryItem(path.relative_to(self.root).as_posix(), mime, version_of(info))
        with open_scoped(self.root, path) as stream:
            if checked_digest(stream, size_limit=info.st_size) != file_digest:
                return False
        thumb = self._library.grid_preview(item, cancel=cancel)
        if thumb is None or not thumb.ready or thumb.mime not in CONTENT_TYPES:
            return False
        with (
            self._original(
                item, path, file_digest, info.st_size, cancel, ref[1] == file_digest
            ) as original,
            self._extra_bodies(item, path, cancel, lambda: False) as extra,
        ):
            if original is None or original.variant.sha256 != ref[1]:
                return False  # other bytes than were sent would be another item
            preview = MediaVariant(
                hashlib.sha256(thumb.data).hexdigest(), len(thumb.data), thumb.mime
            )
            bodies = {"thumb_320": _Body(preview, data=thumb.data), "original": original, **extra}
            created = datetime.fromtimestamp(item.effective_time / 1_000_000, UTC)
            manifest = item_manifest(
                item=ItemRef(*ref),
                kind=kind,
                run_id=run_id_for(item.path, created),
                created_at=created,
                media={name: body.variant for name, body in bodies.items()},
            )
            state, missing = client.post_manifest(manifest)
            if state == "incomplete":
                for body in bodies.values():
                    if cancel.is_set():
                        return False
                    if body.variant.sha256 in missing:
                        self._send(client, body)
                state, _missing = client.post_manifest(manifest)
        return state == "ready"

    @contextmanager
    def _original(
        self,
        item: LibraryItem,
        path: Path,
        digest: str,
        size: int,
        cancel: Event,
        as_before: bool,
    ) -> Iterator[_Body | None]:
        """What is sent as the original, without PC paths in its metadata (``None`` when that cannot be assured, so it
        is not sent at all): an image keeps its other metadata, a video loses all of it. The item is known to the
        gateway by the bytes sent."""

        unchanged = _Body(MediaVariant(digest, size, item.mime, item.width, item.height), path=path)
        if item.kind != "video":
            if as_before:
                yield unchanged
                return
            with open_scoped(self.root, path) as stream:
                data = stream.read(IMAGE_LIMIT + 1)
            try:
                clean = scrub_image(data)
            except Unclean:
                log.warning(
                    "Review gateway: an image was not sent; its metadata could not be cleaned"
                )
                yield None
                return
            if clean is data:
                yield unchanged
                return
            yield _Body(
                MediaVariant(
                    hashlib.sha256(clean).hexdigest(),
                    len(clean),
                    item.mime,
                    item.width,
                    item.height,
                ),
                data=clean,
            )
            return
        with tempfile.TemporaryDirectory(prefix="stablenew-gateway-") as scratch:
            target = Path(scratch) / f"original{path.suffix.lower()}"
            with open_scoped(self.root, path) as source:
                made = self._strip(source, target, cancel.is_set)
            if not made or cancel.is_set():
                if not cancel.is_set():
                    log.warning(
                        "Review gateway: a video was not sent; its metadata could not be removed"
                    )
                yield None
                return
            with target.open("rb") as stream:
                sent = checked_digest(stream, size_limit=VIDEO_LIMIT)
            length = target.stat().st_size
            yield _Body(MediaVariant(sent, length, item.mime, item.width, item.height), path=target)

    @contextmanager
    def _extra_bodies(
        self,
        item: LibraryItem,
        path: Path,
        cancel: Event,
        allow_transcode: Callable[[], bool],
        *,
        wanted: bool = True,
    ) -> Iterator[_Extra]:
        extra = _Extra()
        if item.kind == "image":
            with open_scoped(self.root, path) as stream:
                encoded = encode_preview_1080(stream, item.mime)
            if encoded is not None:
                data, content_type, width, height = encoded
                extra["preview_1080"] = _Body(
                    MediaVariant(
                        hashlib.sha256(data).hexdigest(), len(data), content_type, width, height
                    ),
                    data=data,
                )
            yield extra
            return
        if not wanted or self._transcode is None or not allow_transcode():
            yield extra
            return
        with tempfile.TemporaryDirectory(prefix="stablenew-gateway-") as scratch:
            target = Path(scratch) / "mobile.mp4"
            stop = stop_when_busy(cancel, allow_transcode, self._monotonic)
            with open_scoped(self.root, path) as source:
                made = self._transcode(source, target, stop)
            stopped = stop()
            extra.failed = not made and not stopped and allow_transcode()
            if made and not cancel.is_set():
                with target.open("rb") as stream:
                    mobile_digest = checked_digest(stream, size_limit=VIDEO_LIMIT)
                size = target.stat().st_size
                extra["mobile_video"] = _Body(
                    MediaVariant(mobile_digest, size, "video/mp4"), path=target
                )
            yield extra

    def _send(self, client: GatewayClient, body: _Body) -> None:
        variant = body.variant
        if body.data is not None:
            client.upload_media(variant.sha256, body.data, variant.size)
            return
        assert body.path is not None
        if body.path.is_relative_to(self.root):
            with open_scoped(self.root, body.path) as stream:
                if os.fstat(stream.fileno()).st_size != variant.size:
                    raise SiteOutputError("media_changed")
                client.upload_media(variant.sha256, stream, variant.size)
            return
        with body.path.open("rb") as stream:
            client.upload_media(variant.sha256, stream, variant.size)
