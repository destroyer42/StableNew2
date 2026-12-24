"""Publishes the one verified Mac picture where the same job would save it on this PC (package 4).

It never writes the job record, History or settings, and never talks to the Mac. The picture file is the
publication: its manifest is written first, and the file then appears under its final name in one step that
refuses an existing file.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PIL import Image, PngImagePlugin

from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.pipeline.artifact_contract import artifact_manifest_payload, canonicalize_variant_entry
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.output_naming import JobOutputNames
from src.pipeline.result_contract_v26 import build_diagnostics_descriptor, build_replay_descriptor
from src.pipeline.run_plan import build_run_plan_from_njr
from src.queue.serial_attempt import IMAGE_TARGET, AttemptReceipt, ReceiptOutcome
from src.services.mac_image_request import (
    MAX_PICTURE_BYTES,
    MacImageRefusal,
    MacImageRequest,
    MacPicture,
    verify_picture,
)
from src.state.output_routing import classify_njr_output_route, get_output_route_root
from src.utils.atomic_io import atomic_replace, atomic_write_bytes
from src.utils.image_metadata import build_contract_kv, build_payload_from_manifest
from src.video.serial_result_contract import sha256

if TYPE_CHECKING:
    from src.pipeline.pipeline_runner import PipelineRunner

_SCHEMA = "stablenew.mac-image-publication.v1"
_STAGE = "txt2img"
_STAGING_DIR = "stablenew-mac-staging"
_MAX_MANIFEST_BYTES = 1024 * 1024
#: The app's own records add a little to the picture that the Mac sent.
_MAX_FILE_BYTES = MAX_PICTURE_BYTES + 4 * 1024 * 1024
_NOT_OURS = "The output folder already holds another file under this picture's name. Nothing was overwritten."


def _read(path: Path, limit: int) -> bytes:
    with path.open("rb") as handle:
        body = handle.read(limit + 1)
    if not 0 < len(body) <= limit:
        raise MacImageRefusal(_NOT_OURS)
    return body


def _publish_new(staged: Path, target: Path) -> None:
    """One step, on one volume. ``FileExistsError`` when the name is taken."""
    if os.name == "nt":
        os.rename(staged, target)
    else:
        os.link(staged, target)


class MacPictureCollector:
    """One attempt's publication. ``started`` is the job's stored start, so a restart finds the same names."""

    def __init__(
        self,
        pipeline: PipelineRunner,
        record: NormalizedJobRecord,
        request: MacImageRequest,
        started: datetime | None,
    ) -> None:
        if started is None or record.job_id != request.identity.job_id:
            raise MacImageRefusal("The stored job does not fix where its picture belongs")
        # The queue stores UTC; the PC's file names carry local time.
        utc = started if started.tzinfo else started.replace(tzinfo=UTC)
        self._started = utc.astimezone().replace(tzinfo=None)
        self._created_utc = utc.astimezone(UTC).isoformat()
        self._pipeline = pipeline
        self._record = record
        self._request = request
        # The folder _prepare_run_dir uses for this job; publish() makes it.
        self._route_root = get_output_route_root(
            getattr(record, "path_output_dir", None) or pipeline._runs_base_dir,
            classify_njr_output_route(record),
            create=False,
        )
        # The output folder itself may be a link that the owner made. Nothing below it may be one.
        self._real_root = self._route_root.resolve()
        names = JobOutputNames.for_job(record, self._started)
        folder = f"{self._started:%Y%m%d_%H%M%S}_{names.folder_label(record)}"
        self._stem = names.image_stem(
            _STAGE,
            stage_model=request.settings["model"],
            run_dir=self._route_root / folder,
        )

    def _own(self, path: Path) -> Path:
        if path.resolve() != self._real_root / path.relative_to(self._route_root):
            raise MacImageRefusal("The picture's folder is a link, so StableNew does not use it")
        return path

    def _manifest_path(self, picture: Path) -> Path:
        return self._own(picture.parent / "manifests" / f"{self._stem}.json")

    def _published(self) -> Path | None:
        """Any run folder of this route: the folder that is current now may be a newer one."""
        if not self._route_root.is_dir():
            return None
        name = f"{self._stem}.png"
        found = [folder / name for folder in self._route_root.iterdir() if folder.is_dir()]
        found = [path for path in found if os.path.lexists(path)]
        if len(found) > 1:
            raise MacImageRefusal("The output folder holds this picture more than once")
        return self._own(found[0]) if found else None

    def _require_receipt(self, receipt: AttemptReceipt) -> None:
        ack = receipt.acknowledgement
        if (
            ack.identity != self._request.identity
            or ack.prompt_id != self._request.prompt_id
            or receipt.outcome != ReceiptOutcome.SUCCEEDED
        ):
            raise MacImageRefusal("The receipt belongs to another picture")

    def _manifest(self, path: Path, receipt: AttemptReceipt) -> dict[str, Any]:
        """The manifest at ``path``, proven to be this attempt's."""
        try:
            data = json.loads(_read(path, _MAX_MANIFEST_BYTES).decode("utf-8"))
            ours = data["mac_image"]
            if ours["schema"] != _SCHEMA or ours["receipt"] != receipt.to_dict():
                raise MacImageRefusal(_NOT_OURS)
        except (FileNotFoundError, ValueError, KeyError, TypeError, RecursionError):
            raise MacImageRefusal(_NOT_OURS) from None
        return dict(data)

    def _check(self, body: bytes, manifest: dict[str, Any]) -> None:
        if sha256(body) != manifest["mac_image"].get("file_sha256"):
            raise MacImageRefusal("The saved picture is not the one that StableNew published")
        try:
            with Image.open(io.BytesIO(body), formats=("PNG",)) as image:
                if (image.size, image.mode) != (
                    (self._request.width, self._request.height),
                    "RGB",
                ):
                    raise MacImageRefusal("The saved picture has another size or format")
                image.load()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            raise MacImageRefusal("The saved picture is damaged") from None

    def read_validated_publication(self, receipt: AttemptReceipt) -> dict[str, Any] | None:
        """The History result of a finished publication, ``None`` when there is none. Changes nothing."""
        self._require_receipt(receipt)
        picture = self._published()
        if picture is None:
            return None
        manifest_path = self._manifest_path(picture)
        manifest = self._manifest(manifest_path, receipt)
        if manifest.get("artifact") != self._artifact(picture, manifest_path):
            raise MacImageRefusal(_NOT_OURS)
        self._check(_read(picture, _MAX_FILE_BYTES), manifest)
        return self._result(picture, manifest_path, manifest, receipt)

    def publish(self, receipt: AttemptReceipt, picture: MacPicture, body: bytes) -> dict[str, Any]:
        """Check the bytes against the receipt's picture, then publish once. Never replaces a picture."""
        verify_picture(self._request, picture, body)
        if picture.acknowledgement != receipt.acknowledgement:
            raise MacImageRefusal("The receipt belongs to another picture")
        existing = self.read_validated_publication(receipt)
        if existing is not None:
            return existing
        run_dir = self._pipeline._prepare_run_dir(self._record, self._started).run_dir
        target = self._own(run_dir / f"{self._stem}.png")
        manifest_path = self._manifest_path(target)
        # Beside the real output folder: the same volume, and outside everything a gallery reads.
        staging_root = self._real_root.parent.parent / _STAGING_DIR
        staging_root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix="picture-", dir=staging_root))
        try:
            manifest = self._new_manifest(target, manifest_path, picture, receipt)
            saved = self._with_records(body, target, manifest)
            manifest["mac_image"]["file_sha256"] = sha256(saved)
            staged = atomic_write_bytes(stage / "picture.png", saved)
            text = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")
            staged_manifest = atomic_write_bytes(stage / "picture.json", text)
            self._check(_read(staged, _MAX_FILE_BYTES), self._manifest(staged_manifest, receipt))
            if os.path.lexists(manifest_path):
                # Left by a stop between the two files. Anything that is not this attempt's is refused.
                self._manifest(manifest_path, receipt)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_replace(staged_manifest, manifest_path)
            with suppress(FileExistsError):  # checked below like any picture that was already there
                _publish_new(staged, target)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            with suppress(OSError):  # not empty: something else is staged there
                staging_root.rmdir()
        result = self.read_validated_publication(receipt)
        if result is None:
            raise MacImageRefusal("The saved picture is not in the output folder")
        return result

    def _artifact(self, picture: Path, manifest_path: Path) -> dict[str, Any]:
        return artifact_manifest_payload(
            stage=_STAGE,
            image_or_output_path=picture,
            manifest_path=manifest_path,
            output_paths=[str(picture)],
            job_id=self._record.job_id,
        )

    def _new_manifest(
        self, target: Path, manifest_path: Path, picture: MacPicture, receipt: AttemptReceipt
    ) -> dict[str, Any]:
        """The fields the ComfyUI image leg writes for the same job, plus where the picture came from."""
        settings = dict(self._request.settings)
        graph = json.loads(self._request.graph)
        seed = settings["seed"]
        return {
            "name": target.stem,
            "stage": _STAGE,
            "timestamp": f"{self._started:%Y%m%d_%H%M%S}",
            "job_id": self._record.job_id,
            "image_backend_id": COMFY_IMAGE_BACKEND_ID,
            "model": settings["model"],
            "model_identity": {"checkpoint_sha256": self._request.checkpoint.sha256},
            "original_prompt": self._record.positive_prompt,
            "final_prompt": graph["4"]["inputs"]["text"],
            "original_negative_prompt": self._record.negative_prompt,
            "final_negative_prompt": graph["5"]["inputs"]["text"],
            "path": str(target),
            "output_path": str(target),
            "seed": seed,
            "actual_seed": seed,
            "requested_seed": seed,
            "all_seeds": [seed],
            "config": settings,
            "expected_images": 1,
            "returned_images": 1,
            "saved_images": 1,
            "partial_success": False,
            "mac_image": {
                "schema": _SCHEMA,
                "target": IMAGE_TARGET,
                "receipt": receipt.to_dict(),
                "checkpoint_file": self._request.checkpoint.file,
                "picture_sha256": picture.sha256,
            },
            "artifact": self._artifact(target, manifest_path),
        }

    def _with_records(self, body: bytes, target: Path, manifest: dict[str, Any]) -> bytes:
        """The same pixels with StableNew's embedded records. ComfyUI's own text chunks are not copied."""
        with Image.open(io.BytesIO(body), formats=("PNG",)) as image:
            payload = build_payload_from_manifest(
                image_path=target,
                run_dir=target.parent,
                stage=_STAGE,
                manifest=manifest,
                image_size=image.size,
            )
            info = PngImagePlugin.PngInfo()
            for key, value in build_contract_kv(
                payload,
                job_id=self._record.job_id,
                run_id=target.parent.name,
                stage=_STAGE,
                created_utc=self._created_utc,
            ).items():
                info.add_itxt(key, value, zip=False)
            out = io.BytesIO()
            image.save(out, "PNG", pnginfo=info)
        return out.getvalue()

    def _result(
        self,
        picture: Path,
        manifest_path: Path,
        manifest: dict[str, Any],
        receipt: AttemptReceipt,
    ) -> dict[str, Any]:
        """The PC's own result shape. ``run_id`` is the job id, as the History fence requires."""
        from src.pipeline.pipeline_runner import PipelineRunResult

        record = self._record
        variant = canonicalize_variant_entry(
            {**manifest, "all_paths": [str(picture)], "manifest_path": str(manifest_path)},
            stage=_STAGE,
        )
        snapshot = record.to_queue_snapshot()
        config = thaw_json(record.config or {})
        run = PipelineRunResult(
            run_id=record.job_id,
            success=True,
            error=None,
            variants=[variant],
            learning_records=[],
            randomizer_mode=record.variant_mode or "standard",
            randomizer_plan_size=record.variant_total or 1,
            metadata={
                **config,
                "image_backend_id": COMFY_IMAGE_BACKEND_ID,
                "execution_target": IMAGE_TARGET,
                "output_dir": str(picture.parent),
                "output_route": self._route_root.name,
            },
            stage_plan=cast(Any, build_run_plan_from_njr(record)),
        )
        for key, build in (
            ("replay_descriptor", build_replay_descriptor),
            ("diagnostics_descriptor", build_diagnostics_descriptor),
        ):
            run.metadata[key] = build(run.to_dict(), njr_snapshot=snapshot)
        result: dict[str, Any] = json.loads(json.dumps(run.to_dict()))
        return {**result, "serial_attempt": receipt.to_dict()}


__all__ = ["MacPictureCollector"]
