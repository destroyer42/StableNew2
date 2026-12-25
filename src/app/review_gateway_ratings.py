"""PC side of RG-170: registered rating sets to the review gateway, submitted ratings back into the eval's files.

The sync worker calls ``RatingTaskSync.step`` on its own thread; everything here is blocking file and network work,
never Tk. Outbound only (RG-100 invariant 1). The registration folder and the eval's files are the authorities; what is
kept beside them (``state/``, ``cache/``) can be deleted and is rebuilt.

**Out.** Each registered set (``src/video/video_eval_rating_task.py``) becomes a ``rating_task``: ids, text and media
addressed by SHA-256. Paths, case ids, key files and file names stay here. Every clip is re-encoded the same way with
its container metadata dropped (StableNew clips carry their workflow, backend and a PC path there, which would also
break the blinding) and every picture is re-saved without metadata. While a job runs, a sync step makes at most one clip copy, on the CPU
with few threads in a below-normal-priority process, so a GPU job is not slowed; sets of pictures go first. A copy is
written under a name only its writer uses, decoded before it is installed, and never replaces one that already exists; a
cached copy is decoded once per process before it is first reused, and deleted to be made again if it is damaged.

**Back.** A submission is untrusted input: it must come from a phone this PC paired, not revoked, with the ``review``
scope, and its answers are checked again before ``apply_answers`` writes the eval's own contract. The outcome is saved
before it is acknowledged, so a repeated submission gets the same answer and is never applied twice.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from src.app.rating_history import HistorySender
from src.app.rating_waiting import OutlookSender, rating_acknowledgement
from src.app.review_gateway_client import (
    GatewayClient,
    GatewayConflict,
    GatewayError,
    GatewayRejected,
)
from src.app.review_gateway_protocol import (
    SCHEMA_VERSION,
    utc_now,
    utc_text,
)
from src.app.review_gateway_store import SyncLedger, _local_state_dir
from src.learning import probe_rating
from src.review import review_scores
from src.utils import review_gateway_flags as gateway_flags
from src.utils.atomic_io import atomic_write_bytes
from src.video.clip_audio import clip_has_sound
from src.video.movement_setup import FEATURE as SETUP_FEATURE
from src.video.movement_setup import FORM as SETUP_FORM
from src.video.rating_prepared import open_next, prepared_sets
from src.video.video_eval_rating_task import (
    PROBE_FORM,
    RatingConflict,
    RatingSpec,
    apply_answers,
    check_clip_identity,
    check_key,
    file_digest,
    follow_up_spec,
    is_rated,
    load_rating_specs,
    register_rating_task,
)

log = logging.getLogger(__name__)

FEATURE = gateway_flags.RATING_TASKS
#: An unchanged set is sent again this often, which repairs a gateway that lost its data.
HEARTBEAT_SECONDS = 600.0
#: A cycle encodes at most this many clips, so a large sitting never holds phone decisions back for long.
ENCODES_PER_CYCLE = 4
#: ... and starts none after this long, so submitted answers are asked for again within about half a minute.
ENCODE_SECONDS_PER_CYCLE = 20.0
MOBILE_EDGE = 1280
#: The ranking grid's tiles: three to a phone's width.
THUMB_EDGE = 400
MANY_CLIPS = 6  # task.js shows a choice item with more two to a row: a large probe sitting
#: Near lossless: the owner is judging these clips, so the phone copy must not add artifacts of its own.
RATING_CRF = 18
DESK_NOTE = "Rated on the PC."
_RENDITION = "r1"
_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})
_TASK_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,63}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

VideoEncoder = Callable[[Path, Path, Callable[[], bool]], bool]
#: ``True`` decodes cleanly, ``False`` is damaged, ``None`` could not be checked (no FFmpeg, cancelled, not run).
VideoVerifier = Callable[[Path, Callable[[], bool]], bool | None]

#: A decode of one phone copy (at most 1280 px) is seconds; this only stops a stuck child.
VERIFY_TIMEOUT_SECONDS = 300
#: A cycle checks at most this many cached copies it has not yet checked in this process (self-heal).
CACHE_CHECKS_PER_CYCLE = 8

#: LEARNING-DAILY-TEN: the gateway takes a sitting with items left out.
PARTIAL_FEATURE = gateway_flags.RATING_PARTIAL


def default_rating_folder() -> Path:
    """Where a harness registers a sitting: beside the sync ledger, shared by every checkout on this PC."""

    return _local_state_dir() / "rating_tasks"


def encode_rating_video(source: Path, target: Path, cancelled: Callable[[], bool]) -> bool:
    """H.264/AAC MP4 at most 1280 px with no metadata or chapters; ``False`` when FFmpeg is absent or fails.

    Every clip of every sitting goes through this same encode, so no arm is treated differently.
    """

    from src.app import site_library_video
    from src.pipeline.video import resolve_ffmpeg_executable
    from src.utils import managed_process

    tool = resolve_ffmpeg_executable()
    if tool is None:
        return False
    scale = (
        f"scale=w='min(iw,{MOBILE_EDGE})':h='min(ih,{MOBILE_EDGE})'"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2"
    )
    with source.open("rb") as stream:
        outcome = managed_process.run_bounded(
            [
                str(tool),
                *site_library_video.INPUT_OPTIONS,
                "-nostdin",
                "-filter_threads",
                "1",
                "-threads",
                "2",
                "-i",
                "fd:",
                "-map",
                "0:V:0",
                "-map",
                "0:a:0?",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-vf",
                scale,
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                str(RATING_CRF),
                "-pix_fmt",
                "yuv420p",
                "-threads",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-fflags",
                "+bitexact",
                "-flags:v",
                "+bitexact",
                "-movflags",
                "+faststart",
                "-y",
                str(target),
            ],
            timeout_seconds=600,
            max_stdout_bytes=64 * 1024,
            max_stderr_bytes=4096,
            stdin_file=stream,
            below_normal=True,
            cancel=cancelled,
            memory_limit_mb=1024,
            allow_unenforced_memory_limit=True,
        )
    return outcome.returncode == 0 and target.is_file() and target.stat().st_size > 0


def encode_rating_image(source: Path, target: Path) -> bool:
    """A WebP at most 1280 px on the long edge with none of the source's metadata."""

    try:
        with Image.open(source) as image:
            picture = ImageOps.exif_transpose(image).convert("RGB")
        picture.thumbnail((MOBILE_EDGE, MOBILE_EDGE))
        # A fresh image carries no text chunks, EXIF or profile.
        clean = Image.new("RGB", picture.size)
        clean.paste(picture)
        clean.save(target, "WEBP", quality=90)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return False
    return True


def encode_rating_thumb(source: Path, target: Path) -> bool:
    """A small WebP of a phone copy, for the pictures the phone shows small."""

    try:
        with Image.open(source) as image:
            picture = image.convert("RGB")
        picture.thumbnail((THUMB_EDGE, THUMB_EDGE))
        picture.save(target, "WEBP", quality=80)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return False
    return True


def verify_rating_video(path: Path, cancelled: Callable[[], bool]) -> bool | None:
    """Decode the whole clip to nowhere. Any FFmpeg error output means the copy is damaged.

    ``None`` when this could not be checked (no FFmpeg, cancelled, the check did not run or timed out), which is not
    evidence that the file is bad.
    """

    from src.pipeline.video import resolve_ffmpeg_executable
    from src.utils import managed_process

    tool = resolve_ffmpeg_executable()
    if tool is None:
        return None
    outcome = managed_process.run_bounded(
        [
            str(tool),
            "-hide_banner",
            "-v",
            "error",
            "-nostdin",
            "-threads",
            "2",
            "-i",
            str(path),
            "-f",
            "null",
            "-",
        ],
        timeout_seconds=VERIFY_TIMEOUT_SECONDS,
        max_stdout_bytes=64 * 1024,
        max_stderr_bytes=4096,
        below_normal=True,
        cancel=cancelled,
        memory_limit_mb=1024,
        allow_unenforced_memory_limit=True,
    )
    if outcome.cancelled or outcome.timed_out or outcome.launch_error:
        return None
    return outcome.returncode == 0 and not outcome.stderr.strip() and not outcome.output_truncated


def verify_rating_image(path: Path) -> bool:
    """The WebP opens and decodes with PIL."""

    try:
        with Image.open(path) as image:
            image.load()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        return False
    return True


class RenditionRejected(OSError):
    """A phone copy was made but does not decode, so it was dropped and the set is tried again later."""


class _Waiting(Exception):
    """A rendition is not ready yet (this cycle's encodes or cache checks are used up, or the app is closing)."""


class RatingTaskSync:
    def __init__(
        self,
        folder: Path,
        ledger: SyncLedger,
        *,
        video_encoder: VideoEncoder = encode_rating_video,
        video_verifier: VideoVerifier = verify_rating_video,
        monotonic: Callable[[], float] = time.monotonic,
        prepare: Callable[[bool, Event], None] | None = None,
    ) -> None:
        self.folder = Path(folder)
        #: LEARNING-DAILY-TEN: ``(busy, cancel)``, called first in each step; it may register a sitting.
        self._prepare = prepare
        self._ledger = ledger
        self._video_encoder = video_encoder
        self._video_verifier = video_verifier
        self._monotonic = monotonic
        #: ``task id -> (registration bytes digest, when it was last sent)``; empty after a restart, so all are sent.
        self._sent: dict[str, tuple[str, float]] = {}
        self._encodes_left = 0
        self._encode_until = float("inf")
        self._outlook = OutlookSender(self.folder, HEARTBEAT_SECONDS)
        self._history = HistorySender(self.folder, HEARTBEAT_SECONDS)
        #: Cached copies this process has already decoded once (or written itself); never checked again.
        self._verified: set[Path] = set()
        self._checks_left = 0
        #: For the set being published: files still to be made, and the copies it already has (its waiting note).
        self._left: set[Path] = set()
        self._made: set[str] = set()
        #: RATING-LOOP-2, for the PC's phone window: sets still unanswered at the gateway when it was last asked
        #: (``None``: it does not say), and when the last one was written to the eval files.
        self.waiting: int | None = None
        self.last_applied_at = ""
        #: TO-RATE-FLOW: when the gateway last answered a whole step; "" before the first in this run.
        self.reached_at = ""
        self._history_read = False

    def _read_history(self) -> None:
        """Find when a phone's set was last applied, once per run: on the sync worker, as it reads every state file."""

        for path in (self.folder / "state").glob("*.json"):
            submissions = self._state(path.stem).get("submissions")
            for done in submissions.values() if isinstance(submissions, dict) else ():
                if isinstance(done, dict) and not done.get("reason"):
                    self.last_applied_at = max(self.last_applied_at, str(done.get("at") or ""))
        self._history_read = True

    def step(self, client: GatewayClient, *, busy: bool, cancel: Event) -> None:
        """Apply submitted ratings, then send what changed. Gateway outages propagate to the sync worker."""

        if FEATURE not in client.features:
            self.waiting = None
            return
        if self._prepare is not None:
            try:
                self._prepare(busy, cancel)
            except (OSError, ValueError) as error:  # the other sittings go on
                log.warning("Today's rating set was not made (%s)", type(error).__name__)
        self._exchange(client, busy, cancel)
        if not cancel.is_set():
            self._outlook.step(client, self._monotonic())
            self._history.step(client, self._monotonic())
            self.reached_at = utc_text(utc_now())

    def _exchange(self, client: GatewayClient, busy: bool, cancel: Event) -> None:
        if not self.folder.is_dir():
            return
        specs = {spec.task_id: spec for _path, spec, _error in self._load() if spec is not None}
        self._apply(client, specs, cancel)
        # Applying may have registered a follow-up, and a finished set gives its place to the next prepared one.
        entries = self._load()
        open_next(
            self.folder,
            {spec.task_id: spec for _path, spec, _error in entries if spec is not None},
            cancel.is_set,
        )
        held = {one.task_id for one in prepared_sets(self.folder)}
        from src.app.rating_waiting import clear_unregistered, clear_waiting, note_waiting

        clear_unregistered(self.folder, {path.stem for path, _spec, _error in entries})
        # RATING-LOOP-1: under a running job one clip per step, so a set still arrives while the queue is busy.
        self._encodes_left = 1 if busy else ENCODES_PER_CYCLE
        self._encode_until = self._monotonic() + ENCODE_SECONDS_PER_CYCLE
        self._checks_left = CACHE_CHECKS_PER_CYCLE
        for path, spec, _error in sorted(entries, key=lambda entry: _has_video(entry[1])):
            if cancel.is_set():
                return
            if spec is None or spec.task_id in held:
                continue
            needed = {PROBE_FORM: probe_rating.FEATURE, SETUP_FORM: SETUP_FEATURE}
            if needed.get(str(spec.data.get("form")), "") not in {"", *client.features}:
                note_waiting(self.folder, spec.task_id, "gateway_old")
                continue  # an older gateway would refuse this form: it waits for one that takes it
            try:
                self._left, self._made = set(), set()
                self._publish(client, path, spec, busy, cancel)
                if self._state(spec.task_id).get("status") in {"open", "done"}:
                    clear_waiting(self.folder, spec.task_id)
            except _Waiting:
                if not cancel.is_set():
                    note_waiting(
                        self.folder,
                        spec.task_id,
                        "busy" if busy else "queued",
                        files_left=len(self._left),
                        renditions=self._made,
                    )
            except RatingConflict as error:
                # The detail names files, items and clips only, never a path or an arm.
                log.warning("Rating set %s is not published: %s", spec.task_id, error)
                note_waiting(self.folder, spec.task_id, "not_published")
            except (GatewayConflict, GatewayRejected):
                log.warning("The review gateway refused rating set %s", spec.task_id)
                note_waiting(self.folder, spec.task_id, "refused")
            except (OSError, ValueError) as error:
                # Type only: a message may carry a path.
                log.warning(
                    "Rating set %s is not published (%s)", spec.task_id, type(error).__name__
                )
                reason = "files_gone" if isinstance(error, FileNotFoundError) else "failed"
                note_waiting(self.folder, spec.task_id, reason, renditions=self._made)
        self._withdraw(client, {path.stem for path, _spec, _error in entries})

    def _load(self) -> list[tuple[Path, RatingSpec | None, str]]:
        return load_rating_specs(self.folder)

    # -- per-task state -----------------------------------------------------------------------------------------

    def _state_path(self, task_id: str) -> Path:
        return self.folder / "state" / f"{task_id}.json"

    def _state(self, task_id: str) -> dict[str, Any]:
        try:
            value = json.loads(self._state_path(task_id).read_bytes())
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _save_state(self, task_id: str, **changes: Any) -> None:
        path = self._state_path(task_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        document = {**self._state(task_id), **changes}
        atomic_write_bytes(path, json.dumps(document, indent=1).encode("utf-8"))

    # -- out ----------------------------------------------------------------------------------------------------

    def _rendition(self, source: Path, busy: bool, cancel: Event) -> tuple[Path, dict[str, Any]]:
        """The cached phone copy of one file and its ``media_variant``."""

        info = source.stat()
        image = source.suffix.lower() in _IMAGE_SUFFIXES
        name = hashlib.sha256(
            f"{_RENDITION}|{source}|{info.st_size}|{info.st_mtime_ns}".encode()
        ).hexdigest()
        target = self.folder / "cache" / f"{name}{'.webp' if image else '.mp4'}"
        self._left.add(source)  # removed again once its copy is ready
        if target.is_file():
            self._check_cached_once(target, image, cancel)
        if not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            # Unique per writer: a second process (or thread) must never share this file.
            partial = target.with_name(f"part-{os.getpid()}-{secrets.token_hex(6)}-{target.name}")
            try:
                if image:
                    made = encode_rating_image(source, partial)
                else:
                    if self._encodes_left <= 0 or self._monotonic() >= self._encode_until:
                        raise _Waiting
                    self._encodes_left -= 1
                    made = self._video_encoder(source, partial, cancel.is_set)
                if cancel.is_set():
                    raise _Waiting
                if not made:
                    raise OSError("the phone copy could not be made")
                if not self._decodes(partial, image, cancel):
                    raise RenditionRejected("the phone copy does not decode")
                if cancel.is_set():
                    raise _Waiting
                self._install(partial, target)
                self._verified.add(target)
            finally:
                partial.unlink(missing_ok=True)
        variant = {
            "sha256": file_digest(target),
            "bytes": target.stat().st_size,
            "content_type": "image/webp" if image else "video/mp4",
        }
        self._left.discard(source)
        self._made.add(target.name)
        return target, variant

    def _decodes(self, path: Path, image: bool, cancel: Event) -> bool:
        """``False`` only for a copy that is damaged; one that could not be checked is accepted."""

        if image:
            return verify_rating_image(path)
        return self._video_verifier(path, cancel.is_set) is not False

    @staticmethod
    def _install(partial: Path, target: Path) -> None:
        """Put a verified copy in place unless another writer got there first, whose copy is kept."""

        try:
            os.link(
                partial, target
            )  # fails if the target exists, so a finished copy is never replaced
        except FileExistsError:
            return
        except OSError:
            # No hard links on this volume: the narrow window left is a check and a replace.
            if not target.exists():
                os.replace(partial, target)

    def _check_cached_once(self, target: Path, image: bool, cancel: Event) -> None:
        """Decode a cached copy the first time this process uses it; a damaged one is deleted to be encoded again.

        Bounded per cycle: past the budget the set waits for the next cycle rather than send an unchecked copy.
        """

        if target in self._verified:
            return
        if self._checks_left <= 0:
            raise _Waiting
        self._checks_left -= 1
        verdict = (
            verify_rating_image(target) if image else self._video_verifier(target, cancel.is_set)
        )
        if verdict is None:
            return  # could not be checked now; asked again next cycle
        if verdict:
            self._verified.add(target)
            return
        log.warning("A cached phone copy does not decode and was removed to be made again")
        target.unlink(missing_ok=True)

    def _small_copy(self, files: dict[str, Path], variant: dict[str, Any] | None) -> Any:
        """A picture's small copy, added to ``files``; ``None`` leaves the phone showing the phone copy."""
        if not variant or variant["content_type"] != "image/webp":
            return None
        rendition = files[variant["sha256"]]
        target = rendition.with_name(f"{rendition.stem}-thumb.webp")
        if not target.is_file() or not verify_rating_image(target):
            partial = target.with_name(f"part-{os.getpid()}-{secrets.token_hex(6)}-{target.name}")
            try:
                if not encode_rating_thumb(rendition, partial):
                    return None
                self._install(partial, target)
            finally:
                partial.unlink(missing_ok=True)
        small: dict[str, Any] = {
            "sha256": file_digest(target),
            "bytes": target.stat().st_size,
            "content_type": "image/webp",
        }
        self._made.add(target.name)
        files[small["sha256"]] = target
        return small

    def _manifest(
        self,
        spec: RatingSpec,
        busy: bool,
        cancel: Event,
        *,
        mark_sound: bool = False,
        thumbs: bool = False,
        reference_thumbs: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Path]]:
        """The ``rating_task`` for a set and ``{digest: cached file}``. Only ids, text and media leave."""

        files: dict[str, Path] = {}
        waiting = False
        # A partial sitting's picture may have been deleted (moved to the archive) since it was picked.
        moved = (
            {unit.path: review_scores.locate(unit) for unit in review_scores.sitting_items(spec)}
            if spec.partial
            else {}
        )

        def media(value: str) -> dict[str, Any] | None:
            nonlocal waiting
            try:
                target, variant = self._rendition(
                    moved.get(spec.path(value)) or spec.path(value), busy, cancel
                )
            except _Waiting:
                waiting = True  # keep going: encode what this cycle still can
                return None
            files[variant["sha256"]] = target
            return variant

        # Only a ranking with per-picture criteria is shown as a grid (the phone's grid.js).
        grid = spec.kind == "ranking" and any(c.get("scope") == "clip" for c in spec.criteria)
        items = []
        for item in spec.items:
            entry: dict[str, Any] = {
                k: item[k] for k in ("item_id", "title", "context") if item.get(k)
            }
            if item.get("checklist"):  # RG-RANK: text shown once above the grid
                entry["checklist"] = list(item["checklist"])
            if item.get("reference"):
                entry["reference"] = media(item["reference"])
                if reference_thumbs and spec.kind == "ranking":
                    if small := self._small_copy(files, entry["reference"]):
                        entry["reference_thumb"] = small
            entry["clips"] = []
            many = spec.kind == "choice" and len(item.get("clips", [])) > MANY_CLIPS
            for c in item.get("clips", []):
                clip = {"clip_id": c["clip_id"], "label": c["label"], "media": media(c["path"])}
                variant = clip["media"]
                if mark_sound and variant and clip_has_sound(files[variant["sha256"]]):
                    clip["has_sound"] = True
                if thumbs and (grid or many) and (small := self._small_copy(files, variant)):
                    clip["thumb"] = small
                entry["clips"].append(clip)
            items.append(entry)
        if waiting:
            raise _Waiting
        manifest = self._header(spec, "open")
        manifest["items"] = items
        return manifest, files

    @staticmethod
    def _header(spec: RatingSpec, state: str) -> dict[str, Any]:
        created = datetime.fromisoformat(str(spec.data["created_at"]).replace("Z", "+00:00"))
        header: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "type": "rating_task",
            "task_id": spec.task_id,
            "title": spec.data["title"],
            "kind": spec.kind,
            "state": state,
            "instructions": spec.data.get("instructions", ""),
            "created_at": utc_text(created if created.tzinfo else created.replace(tzinfo=UTC)),
            "criteria": spec.criteria,
        }
        if spec.data.get("follow_up_of"):
            header["follow_up_of"] = spec.data["follow_up_of"]
        if spec.data.get("form"):
            header["form"] = spec.data["form"]
        return header

    def _publish(
        self, client: GatewayClient, path: Path, spec: RatingSpec, busy: bool, cancel: Event
    ) -> None:
        state = self._state(spec.task_id)
        if state.get("status") == "done":
            return
        content = path.read_bytes()
        if spec.partial:
            content += spec.result_path("index").read_bytes()  # an item rated on the PC changes it
        digest = hashlib.sha256(content).hexdigest()
        sent = self._sent.get(spec.task_id)
        if sent and sent[0] == digest and self._monotonic() - sent[1] < HEARTBEAT_SECONDS:
            return
        if is_rated(spec):
            # Rated at the desk (or before): a phone that was shown it sees it done, otherwise it never appears.
            manifest = state.get("manifest")
            if manifest:
                client.post_rating_task({**manifest, "state": "done", "note": DESK_NOTE})
            self._save_state(spec.task_id, status="done")
            self._discard_renditions()
            return
        check_key(spec)
        check_clip_identity(spec)
        manifest, files = self._manifest(
            spec,
            busy,
            cancel,
            mark_sound=gateway_flags.ITEM_SOUND in client.features,
            thumbs=gateway_flags.RATING_THUMBS in client.features,
            reference_thumbs=gateway_flags.RATING_REFERENCE_THUMBS in client.features,
        )
        if spec.partial and PARTIAL_FEATURE in client.features:
            # An older gateway is not told: it then wants every item answered.
            rated = review_scores.rated_items(spec)
            manifest["partial"] = True
            for item in manifest["items"]:
                if item["item_id"] in rated:
                    item["rated"] = True
        status, missing = client.post_rating_task(manifest)
        if status == "incomplete":
            for name in sorted(missing):
                if cancel.is_set():
                    return
                target = files[name]
                with target.open("rb") as stream:
                    client.upload_rating_media(name, stream, target.stat().st_size)
            status, _missing = client.post_rating_task(manifest)
        if status != "ready":
            return
        self._sent[spec.task_id] = (digest, self._monotonic())
        renditions = sorted({target.name for target in files.values()})
        # TO-RATE-HISTORY: when the phone first got it. An open set from before this was kept stays without.
        first = {} if state.get("status") == "open" else {"sent_at": utc_text(utc_now())}
        self._save_state(
            spec.task_id, status="open", manifest=manifest, renditions=renditions, **first
        )

    def _withdraw(self, client: GatewayClient, registered: set[str]) -> None:
        """A removed registration leaves the phone."""

        for path in (self.folder / "state").glob("*.json"):
            task_id = path.stem
            state = self._state(task_id)
            if task_id in registered or state.get("status") != "open" or not state.get("manifest"):
                continue
            try:
                client.post_rating_task({**state["manifest"], "state": "withdrawn"})
            except (GatewayConflict, GatewayRejected):
                log.warning("The review gateway refused to withdraw rating set %s", task_id)
                continue
            self._sent.pop(task_id, None)
            self._save_state(task_id, status="withdrawn")
            self._discard_renditions()

    def _discard_renditions(self) -> None:
        """The phone copies are private content: keep only those an open set still uses."""

        from src.app.rating_waiting import kept_renditions

        wanted = kept_renditions(self.folder)
        for path in (self.folder / "state").glob("*.json"):
            state = self._state(path.stem)
            if state.get("status") == "open":
                wanted.update(state.get("renditions", []))
        for path in (self.folder / "cache").glob("*"):
            if path.name not in wanted:
                path.unlink(missing_ok=True)

    # -- back ---------------------------------------------------------------------------------------------------

    def _apply(self, client: GatewayClient, specs: Mapping[str, RatingSpec], cancel: Event) -> None:
        if not self._history_read:
            self._read_history()
        submissions, self.waiting = client.rating_submissions()
        for raw in submissions:
            if cancel.is_set():
                return
            if not isinstance(raw, dict):
                continue
            submission_id, task_id = raw.get("submission_id"), raw.get("task_id")
            if not (isinstance(submission_id, str) and _UUID.fullmatch(submission_id)):
                continue  # nothing to acknowledge
            if not (isinstance(task_id, str) and _TASK_ID.fullmatch(task_id)):
                client.acknowledge_rating(rating_acknowledgement(submission_id, "invalid_record"))
                self._answered()
                continue
            done = self._state(task_id).get("submissions", {}).get(submission_id)
            if done is None:
                done = self._outcome(raw, specs.get(task_id), task_id)
                if done is None:
                    continue  # not decidable now: it stays pending and is asked again
                outcomes = {**self._state(task_id).get("submissions", {}), submission_id: done}
                if done["reason"]:
                    self._save_state(task_id, submissions=outcomes)
                    self._sent.pop(task_id, None)
                else:
                    # RATING-LOOP-1: when it came in and what it said, for ``tools/rating_inbox.py``.
                    done.update(at=utc_text(utc_now()), answers=raw.get("answers"))
                    self._save_state(task_id, status="done", submissions=outcomes)
                    self.last_applied_at = done["at"]
                    self._discard_renditions()
                log.info(
                    "Phone ratings for %s: %s",
                    task_id,
                    done["reason"] or "written to the eval files",
                )
            client.acknowledge_rating(
                rating_acknowledgement(submission_id, done["reason"], done["reveal"])
            )
            self._answered()

    def _answered(self) -> None:
        if self.waiting:
            self.waiting -= 1

    def _outcome(
        self, raw: Mapping[str, Any], spec: RatingSpec | None, task_id: str
    ) -> dict[str, Any] | None:
        def refused(reason: str) -> dict[str, Any]:
            return {"reason": reason, "reveal": []}

        device_id = raw.get("device_id")
        device = self._ledger.device(device_id) if isinstance(device_id, str) else None
        if device is None or device.revoked:
            return refused("revoked_device")
        if "review" not in device.scopes:
            return refused("not_granted")
        if spec is None:
            # A file that is there but unreadable is waited for; a removed one is refused.
            return None if (self.folder / f"{task_id}.json").exists() else refused("unknown_task")
        try:
            reveal = apply_answers(spec, raw.get("answers"))
        except RatingConflict as error:
            return refused(error.reason)
        except OSError:
            log.warning("Phone ratings for %s are waiting for the eval files", task_id)
            return None
        follow = follow_up_spec(spec, reveal)
        if follow is not None:
            try:
                register_rating_task(follow, self.folder)
            except (OSError, ValueError):
                log.warning("The follow-up question for %s could not be registered", task_id)
        return {"reason": "", "reveal": reveal}


def _has_video(spec: RatingSpec | None) -> bool:
    if spec is None:
        return False
    return any(
        Path(value).suffix.lower() not in _IMAGE_SUFFIXES
        for item in spec.items
        for value in [item.get("reference"), *(c["path"] for c in item.get("clips", []))]
        if value
    )


__all__ = [
    "FEATURE",
    "HEARTBEAT_SECONDS",
    "GatewayError",
    "RatingTaskSync",
    "RenditionRejected",
    "default_rating_folder",
    "encode_rating_image",
    "encode_rating_video",
    "verify_rating_image",
    "verify_rating_video",
]
