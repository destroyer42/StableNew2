"""PHONE-UPLOAD: the ``file_upload`` control - a picture or video from the phone, fetched, checked and filed.

Three steps, joined only by the ledger's ``phone_upload`` row:

1. ``FileUploadHandler`` (the outbox reader) notes the request and leaves it unanswered.
2. ``UploadFetcher`` (a thread the sync worker starts) downloads it to a private folder beside the ledger, compares its
   hash and has ``phone_upload_media`` make the clean copy. A large file so delays no decision and no heartbeat.
3. The next time the request is read, the phone's grants having been checked again, the handler files the clean copy and
   answers. The gateway then deletes its own.

Each step can be repeated after a stop: the clean copy's name is fixed when the request is first seen and the Motion
Library finds a video by its hash. Nothing here queues a job. Logs hold 8 characters of the id and a closed code.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import mmap
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

from src.app import phone_upload_media as media
from src.app.phone_control import sections_uploads
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    SectionSource,
    StillWorking,
)
from src.app.review_gateway_client import (
    GatewayClient,
    GatewayError,
    GatewayUnavailable,
    SinkFailed,
)
from src.app.review_gateway_protocol import (
    SHA256,
    ControlRequest,
    ProtocolError,
    parse_timestamp,
    parse_uuid,
    utc_now,
    utc_text,
)
from src.app.review_gateway_store import PhoneUpload, SyncLedger
from src.app.site_library_reconcile import key_for
from src.utils.atomic_io import atomic_replace
from src.utils.thread_registry import get_thread_registry
from src.video.motion_library.hashing import sha256_file
from src.video.motion_library.importer import import_video
from src.video.motion_library.models import LOCATOR_MANAGED
from src.video.motion_library.store import LibraryError

log = logging.getLogger(__name__)

FOLDER = "phone_uploads"
TAGS = {"drag_video": "ttm-drag", "mask_video": "ttm-mask"}
_FIELDS = ("purpose", "media_type", "size", "sha256")
#: Free space that must remain after a file is fetched or filed.
FREE_SPACE_RESERVE = 1024**3
#: A fault of this PC (a full disk, no FFmpeg) is tried this often, this far apart, before the phone is told.
TRIES = 5
RETRY_SECONDS = 60.0
#: A request the gateway has not listed for this long was withdrawn. If it does come back, it is fetched again.
UNSEEN = timedelta(days=1)
_SEEN_EVERY = timedelta(minutes=10)


def staging(ledger: SyncLedger) -> Path:
    return ledger.path.parent / FOLDER


def _require_space(folder: Path, size: int) -> None:
    if shutil.disk_usage(folder).free < size + FREE_SPACE_RESERVE:
        raise OSError("disk_full")


def _refused(code: str, detail: str = "choice_unavailable") -> ActionRefused:
    return ActionRefused(detail, result={"code": code})


def _checked(params: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The upload's id and its declared facts; the gateway is not trusted to have checked them."""

    if set(params) != {"upload_id", *_FIELDS}:
        raise ActionRefused("setting_unknown")
    asked = {name: params[name] for name in _FIELDS}
    try:
        upload_id = parse_uuid(params["upload_id"])
    except ProtocolError:
        raise ActionRefused("setting_invalid") from None
    purpose, size, digest = asked["purpose"], asked["size"], asked["sha256"]
    if type(size) is not int or size < 1:
        raise ActionRefused("setting_invalid")
    if not (isinstance(digest, str) and SHA256.fullmatch(digest)):
        raise ActionRefused("setting_invalid")
    if not isinstance(purpose, str) or asked["media_type"] not in sections_uploads.MEDIA_TYPES.get(
        purpose, ()
    ):
        raise _refused("not_allowed")
    if size > sections_uploads.max_bytes(purpose):
        raise _refused("too_many_bytes")
    return upload_id, asked


class FileUploadHandler(ControlHandler):
    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        return sections_uploads.section_sources()

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        ledger: SyncLedger | None = context.ledger
        if ledger is None:
            raise ActionRefused("control_unavailable")
        upload_id, asked = _checked(request.params)
        known, now = ledger.upload(upload_id), utc_now()
        if known is not None and known.asked != asked:
            raise ActionRefused("setting_invalid")  # an id is one file, for good
        if known is None or (
            known.state in ("waiting", "clean") and _older(known, now, _SEEN_EVERY)
        ):
            suffix = "png" if asked["purpose"] == "start_picture" else "mp4"
            name = f"phone-{now:%Y%m%dT%H%M%SZ}-{upload_id[:8]}.{suffix}"
            ledger.want_upload(upload_id, asked, name, utc_text(now))
        if known is None or known.state == "waiting":
            raise StillWorking
        if known.state in ("refused", "dropped"):
            raise _refused(str(known.result.get("code") or "file_gone"))
        return CompiledAction(
            (),
            ("Files what the phone sent. Nothing is queued.",),
            (),
            ("file_upload", upload_id, asked["sha256"]),
            reprocess=False,
            kind="rework",
            title="File from the phone",
            apply=lambda _receipt: self._file(context, ledger, known),
        )

    def _file(
        self, context: ControlContext, ledger: SyncLedger, upload: PhoneUpload
    ) -> Mapping[str, Any]:
        if upload.state == "filed":
            return upload.result
        clean = staging(ledger) / upload.name
        purpose = upload.asked["purpose"]
        try:
            if not clean.is_file():  # the private folder was emptied: fetch it again
                ledger.set_upload(upload.upload_id, "waiting", {}, was="clean")
                raise StillWorking
            if purpose == "start_picture":
                where = {"library_id": _file_picture(context, clean, upload.result["sha256"])}
            else:
                where = {"motion_id": _file_video(context, clean, TAGS[purpose])}
        except OSError as error:
            log.warning("A phone upload could not be filed (%s)", type(error).__name__)
            raise _refused("write_failed", "compile_failed") from error
        result = {**upload.result, "purpose": purpose, **where}
        ledger.set_upload(upload.upload_id, "filed", result, was="clean")
        _remove(clean)
        return result


def _older(upload: PhoneUpload, now: datetime, age: timedelta) -> bool:
    return parse_timestamp(upload.seen_at) + age < now


def _file_picture(context: ControlContext, clean: Path, digest: str) -> str:
    """Copy it below the Output root, where the Output index finds it; returns the library id it will have."""

    if context.output_root is None:
        raise ActionRefused("control_unavailable")
    month = (
        f"{clean.name[6:10]}-{clean.name[10:12]}"  # of the name, so a repeat finds the same file
    )
    relative = f"{FOLDER}/{month}/{clean.name}"
    target = context.output_root / relative
    if not (target.is_file() and sha256_file(target, None) == digest):
        target.parent.mkdir(parents=True, exist_ok=True)
        _require_space(target.parent, clean.stat().st_size)
        partial = target.with_suffix(".part")
        try:
            shutil.copyfile(clean, partial)
            atomic_replace(partial, target)
        finally:
            _remove(partial)
    return key_for(relative)


def _file_video(context: ControlContext, clean: Path, tag: str) -> str:
    try:
        store = context.video.motion_library()
    except (AttributeError, LibraryError, RuntimeError, ValueError) as error:
        raise _refused("write_failed", "video_unavailable") from error
    _require_space(store.root, clean.stat().st_size)
    outcome = import_video(store, clean, mode=LOCATOR_MANAGED, annotations={"tags": [tag]})
    if not outcome.ok:
        raise _refused("write_failed", "compile_failed")
    return outcome.asset_id


def _remove(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


class _Mapped(mmap.mmap):
    """A file as the ``bytes`` the checker reads, without a copy of it on the heap."""

    def startswith(self, prefix: bytes) -> bool:
        return self[: len(prefix)] == prefix


#: What one file can cause outside the checker's own refusals (its decoders run in child processes).
FILE_FAULTS = (
    OSError,
    ValueError,
    TypeError,
    LookupError,
    ArithmeticError,
    RuntimeError,
    MemoryError,
)


class UploadFetcher:
    """Fetches and checks the waiting files, one at a time, on a thread that ends when none is left."""

    def __init__(
        self,
        ledger: SyncLedger,
        stopped: Callable[[], bool],
        *,
        check: Callable[..., media.CleanMedia] = media.clean_upload,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ledger = ledger
        self._stopped = stopped
        self._check = check
        self._monotonic = monotonic
        self._thread: threading.Thread | None = None
        #: Upload id -> failures so far, and when to try again. A restart starts the count anew.
        self._failed: dict[str, tuple[int, float]] = {}

    def step(self, client: GatewayClient) -> None:
        """Called by the sync worker each full cycle; never waits for a file."""

        if self._thread is not None and self._thread.is_alive():
            return
        self._drop_unwanted()
        if self._due() and not self._stopped():
            self._thread = get_thread_registry().spawn(
                target=self._run,
                args=(client,),
                name="Phone upload",
                purpose="Fetch and check a file sent from the phone",
            )

    def join(self, timeout: float) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _due(self) -> list[PhoneUpload]:
        now = self._monotonic()
        return [
            upload
            for upload in self._ledger.uploads("waiting")
            if self._failed.get(upload.upload_id, (0, now))[1] <= now
        ]

    def _drop_unwanted(self) -> None:
        """Forget what was answered without being filed (a revoked phone) or is no longer asked for."""

        now, kept = utc_now(), set()
        for upload in self._ledger.uploads("waiting", "clean"):
            answered = self._ledger.outcome_for_key(upload.upload_id) is not None
            if answered:
                self._ledger.set_upload(upload.upload_id, "dropped", {}, was=upload.state)
            elif upload.state == "clean" and _older(upload, now, UNSEEN):
                self._ledger.set_upload(upload.upload_id, "waiting", {}, was="clean")
            elif upload.state == "clean":
                kept.add(upload.name)
        folder = staging(self._ledger)
        if folder.is_dir():
            for path in folder.iterdir():
                if path.name not in kept:
                    _remove(path)

    def _run(self, client: GatewayClient) -> None:
        for upload in self._due():
            if self._stopped():
                return
            if _older(upload, utc_now(), UNSEEN):
                continue
            short = upload.upload_id[:8]
            try:
                result = self._fetch(client, upload)
            except media.UploadRefused as refused:
                if refused.code == "cancelled":
                    return
                if refused.retryable and not self._give_up(upload):
                    continue
                code = "write_failed" if refused.code == "destination_exists" else refused.code
                self._ledger.set_upload(upload.upload_id, "refused", {"code": code}, was="waiting")
                log.info("Phone upload %s refused: %s", short, code)
            except GatewayError as error:  # not the file's fault, and not counted against it
                log.info("Phone upload %s waits: %s", short, error)
                return
            except FILE_FAULTS as error:  # one bad file must not stop the others
                log.warning("Phone upload %s failed (%s)", short, type(error).__name__)
                if self._give_up(upload):
                    self._ledger.set_upload(
                        upload.upload_id, "refused", {"code": "write_failed"}, was="waiting"
                    )
            else:
                self._ledger.set_upload(upload.upload_id, "clean", result, was="waiting")
                self._failed.pop(upload.upload_id, None)

    def _give_up(self, upload: PhoneUpload) -> bool:
        count = self._failed.get(upload.upload_id, (0, 0.0))[0] + 1
        self._failed[upload.upload_id] = (count, self._monotonic() + RETRY_SECONDS)
        return count >= TRIES

    def _fetch(self, client: GatewayClient, upload: PhoneUpload) -> dict[str, Any]:
        """Download, compare, clean. Returns both hashes for the receipt."""

        asked, folder = upload.asked, staging(self._ledger)
        folder.mkdir(parents=True, exist_ok=True)
        _require_space(folder, asked["size"] + media.VIDEO_RESULT_BYTES)
        sent, clean = folder / f"{upload.upload_id}.sent", folder / upload.name
        try:
            with sent.open("wb") as sink:
                try:
                    there = client.download_upload(
                        upload.upload_id, sink, asked["size"], self._stopped
                    )
                except GatewayError as error:
                    if str(error) == "response_too_large":
                        raise media.UploadRefused(cast(Any, "hash_mismatch")) from None
                    raise
                except SinkFailed as error:
                    raise OSError("write_failed") from error
            if not there:
                raise media.UploadRefused(cast(Any, "file_gone"))
            if sent.stat().st_size < asked["size"]:
                raise GatewayUnavailable("download_cut_short")
            with (
                sent.open("rb") as stream,
                _Mapped(stream.fileno(), 0, access=mmap.ACCESS_READ) as data,
            ):
                if hashlib.sha256(data).hexdigest() != asked["sha256"]:
                    raise media.UploadRefused(cast(Any, "hash_mismatch"))
                _remove(clean)  # of a run that stopped before it was recorded
                made = self._check(
                    cast(bytes, data),
                    asked["purpose"],
                    asked["media_type"],
                    clean,
                    cancel=self._stopped,
                )
            return {"source_sha256": made.source_sha256, "sha256": made.sha256}
        finally:
            _remove(sent)


HANDLER = FileUploadHandler()

__all__ = ["HANDLER", "FileUploadHandler", "UploadFetcher", "staging"]
