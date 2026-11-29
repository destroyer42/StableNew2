"""Orchestration layer for native SVD runs."""

from __future__ import annotations

import hashlib
import logging
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.controller.runtime_state import CancellationError, CancelToken
from src.video.container_metadata import write_video_container_metadata
from src.video.loop_export import build_loop_frames
from src.video.svd_config import SVDConfig
from src.video.svd_errors import (
    SVDExportError,
    SVDInputError,
    SVDModelLoadError,
    SVDPostprocessError,
)
from src.video.svd_models import SVDResult
from src.video.svd_portable_provenance import (
    PortableVideoProvenanceError,
    build_svd_portable_provenance,
    compute_video_media_content_sha256,
    verify_portable_svd_video_media_content,
    write_portable_svd_video_provenance,
)
from src.video.svd_postprocess import (
    SVDPostprocessRunner,
    get_effective_svd_export_fps,
    validate_svd_postprocess_config,
)
from src.video.svd_preprocess import prepare_svd_input, validate_svd_source_image
from src.video.svd_registry import build_svd_artifact_stem, write_svd_run_manifest
from src.video.svd_service import SVDService, balanced_decode_chunk_size
from src.video.video_export import export_video_gif, export_video_mp4, save_video_frames

logger = logging.getLogger(__name__)


class SVDRunner:
    """Coordinates preprocess, frame generation, export, and manifest writeback."""

    def __init__(
        self,
        *,
        service: SVDService | None = None,
        output_root: str | Path,
        status_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._service = service or SVDService()
        self._output_root = Path(output_root)
        self._status_callback = status_callback

    def dry_validate(self, *, source_image_path: str | Path, config: SVDConfig) -> None:
        validate_svd_source_image(source_image_path)
        available, reason = self._service.is_available()
        if not available:
            raise SVDModelLoadError(reason or "SVD runtime is unavailable")
        valid, reason = validate_svd_postprocess_config(config)
        if not valid:
            raise SVDPostprocessError(reason or "SVD postprocess configuration is invalid")

    @staticmethod
    def _capture_native_final_frame(
        frames: list[Any], provenance_context: Mapping[str, Any] | None
    ) -> dict[str, Any] | None:
        """Save the last generated frame (pre-postprocess) when a sequence segment asked for it."""

        request = (provenance_context or {}).get("sequence_capture")
        target = request.get("native_final_frame_path") if isinstance(request, Mapping) else None
        if not target or not frames:
            return None
        path = Path(str(target))
        path.parent.mkdir(parents=True, exist_ok=True)
        last = frames[-1]
        last.convert("RGB").save(path, format="PNG")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return {
            "path": str(path),
            "sha256": digest,
            "frame_index": len(frames) - 1,
            "width": last.size[0],
            "height": last.size[1],
        }

    def run(
        self,
        *,
        source_image_path: str | Path,
        config: SVDConfig,
        job_id: str,
        cancel_token: CancelToken | None = None,
        provenance_context: Mapping[str, Any] | None = None,
    ) -> SVDResult:
        self._output_root.mkdir(parents=True, exist_ok=True)
        temp_dir = self._output_root / "_svd_temp" / job_id
        frames: list = []
        source_path = Path(source_image_path)
        owned_outputs: list[Path] = []
        output_existence: dict[Path, bool] = {}
        try:
            self._ensure_not_cancelled(cancel_token, "native SVD preflight")
            valid, reason = validate_svd_postprocess_config(config)
            if not valid:
                raise SVDPostprocessError(reason or "SVD postprocess configuration is invalid")
            logger.info(
                "[SVD] start job=%s source=%s model=%s frames=%s fps=%s decode_chunk=%s effective_decode_chunk=%s format=%s",
                job_id,
                source_path.name,
                config.inference.model_id,
                config.inference.num_frames,
                config.inference.fps,
                config.inference.decode_chunk_size,
                balanced_decode_chunk_size(
                    config.inference.num_frames, config.inference.decode_chunk_size
                ),
                config.output.output_format,
            )
            self._emit_status(stage_detail="preflight", progress=0.05)
            self._emit_status(stage_detail="loading_model", progress=0.1)
            prepare_runtime = getattr(self._service, "prepare_runtime", None)
            if callable(prepare_runtime):
                prepare_runtime(config=config.inference, cancel_token=cancel_token)
            self._ensure_not_cancelled(cancel_token, "native SVD model loading")
            self._emit_status(stage_detail="preprocess", progress=0.2)
            try:
                preprocess = prepare_svd_input(
                    source_path=source_path,
                    config=config.preprocess,
                    temp_dir=temp_dir,
                )
            except SVDInputError:
                raise
            except Exception as exc:
                raise SVDInputError(f"SVD preprocessing failed: {exc}") from exc
            self._ensure_not_cancelled(cancel_token, "native SVD preprocessing")
            logger.info(
                "[SVD] preprocess prepared=%s original=%sx%s target=%sx%s resize=%s resized=%s padded=%s cropped=%s",
                preprocess.prepared_path.name,
                preprocess.original_width,
                preprocess.original_height,
                preprocess.target_width,
                preprocess.target_height,
                preprocess.resize_mode,
                preprocess.was_resized,
                preprocess.was_padded,
                preprocess.was_cropped,
            )
            self._emit_status(
                stage_detail="inference",
                progress=0.25,
                current_step=0,
                total_steps=0,
            )
            frames = self._service.generate_frames(
                prepared_image_path=preprocess.prepared_path,
                config=config.inference,
                cancel_token=cancel_token,
                status_callback=self._map_inference_status,
            )
            self._ensure_not_cancelled(cancel_token, "native SVD inference")
            logger.info("[SVD] inference completed frame_count=%s", len(frames))
            capture_request = (provenance_context or {}).get("sequence_capture")
            if isinstance(capture_request, Mapping) and capture_request.get(
                "native_final_frame_path"
            ):
                # Owned like every other output, so a failure later in this run removes the file it wrote.
                self._track_output(
                    capture_request["native_final_frame_path"], owned_outputs, output_existence
                )
            native_final_frame = self._capture_native_final_frame(frames, provenance_context)
            postprocess_enabled = any(
                (
                    config.postprocess.face_restore.enabled,
                    config.postprocess.interpolation.enabled,
                    config.postprocess.upscale.enabled,
                )
            )
            if postprocess_enabled:
                self._ensure_not_cancelled(cancel_token, "native SVD postprocess")
                self._emit_status(
                    stage_detail="postprocess",
                    progress=0.6,
                    current_step=0,
                    total_steps=sum(
                        1
                        for enabled in (
                            config.postprocess.face_restore.enabled,
                            config.postprocess.interpolation.enabled,
                            config.postprocess.upscale.enabled,
                        )
                        if enabled
                    ),
                )
            try:
                frames, postprocess_metadata = SVDPostprocessRunner(
                    status_callback=self._map_postprocess_status,
                    cancel_token=cancel_token,
                ).process_frames(
                    frames=frames,
                    config=config,
                    work_dir=temp_dir / "postprocess",
                    # Warn and run: smoothing never fails the job.  A sequence segment holds frames instead,
                    # so its saved frames still match the plan's rate.
                    interpolation_fallback="hold"
                    if isinstance(capture_request, Mapping)
                    else "unsmoothed",
                )
            except CancellationError:
                raise
            except SVDPostprocessError:
                raise
            except Exception as exc:
                raise SVDPostprocessError(f"SVD postprocess failed: {exc}") from exc
            self._ensure_not_cancelled(cancel_token, "native SVD postprocess")
            logger.info(
                "[SVD] postprocess completed frame_count=%s applied=%s",
                len(frames),
                list((postprocess_metadata or {}).get("applied") or []),
            )
            effective_fps = get_effective_svd_export_fps(
                base_fps=config.inference.fps,
                postprocess_metadata=postprocess_metadata,
                interpolation_multiplier=config.postprocess.interpolation.multiplier,
            )

            # Loop / ping-pong (PR-VID-LOOP-303): the exported sequence, after postprocess, at the rate it plays.
            frames, export_record = build_loop_frames(
                frames,
                mode=config.output.loop_mode,
                extend_to_seconds=config.output.extend_to_seconds,
                fps=effective_fps,
            )
            if export_record["mode"] != "none" or export_record["cycles"] > 1:
                logger.info(
                    "[SVD] loop export mode=%s cycles=%s frames=%s seconds=%s",
                    export_record["mode"],
                    export_record["cycles"],
                    export_record["output_frame_count"],
                    export_record["output_seconds"],
                )

            stem = str(
                (provenance_context or {}).get("output_stem") or ""
            ) or build_svd_artifact_stem(source_image_path=source_path, job_id=job_id)
            video_path = None
            gif_path = None
            frame_paths: list[Path] = []
            thumbnail_path = None

            self._ensure_not_cancelled(cancel_token, "native SVD export")
            self._emit_status(stage_detail="encoding", progress=0.85)
            try:
                if config.output.save_frames:
                    frame_dir = self._output_root / f"{stem}_frames"
                    self._track_output(frame_dir, owned_outputs, output_existence)
                    frame_paths = save_video_frames(
                        frames=frames, output_dir=frame_dir, prefix="frame"
                    )
                    for frame_path in frame_paths:
                        self._track_output(frame_path, owned_outputs, output_existence)

                if config.output.output_format == "mp4":
                    output_path = self._output_root / f"{stem}.mp4"
                    self._track_output(output_path, owned_outputs, output_existence)
                    video_path = export_video_mp4(
                        frames=frames,
                        output_path=output_path,
                        fps=effective_fps,
                        cancel_token=cancel_token,
                    )
                    self._track_output(video_path, owned_outputs, output_existence)
                elif config.output.output_format == "gif":
                    output_path = self._output_root / f"{stem}.gif"
                    self._track_output(output_path, owned_outputs, output_existence)
                    gif_path = export_video_gif(
                        frames=frames,
                        output_path=output_path,
                        fps=effective_fps,
                        cancel_token=cancel_token,
                    )
                    self._track_output(gif_path, owned_outputs, output_existence)
                elif not frame_paths:
                    frame_dir = self._output_root / f"{stem}_frames"
                    self._track_output(frame_dir, owned_outputs, output_existence)
                    frame_paths = save_video_frames(
                        frames=frames, output_dir=frame_dir, prefix="frame"
                    )
                    for frame_path in frame_paths:
                        self._track_output(frame_path, owned_outputs, output_existence)

                if config.output.save_preview_image and frames:
                    thumbnail_path = self._output_root / f"{stem}_preview.png"
                    self._track_output(thumbnail_path, owned_outputs, output_existence)
                    frames[0].save(thumbnail_path, format="PNG")
            except CancellationError:
                raise
            except SVDExportError:
                raise
            except Exception as exc:
                raise SVDExportError(f"SVD export failed: {exc}") from exc
            self._ensure_not_cancelled(cancel_token, "native SVD export")

            result = SVDResult(
                source_image_path=source_path,
                video_path=video_path,
                gif_path=gif_path,
                frame_paths=frame_paths,
                thumbnail_path=thumbnail_path,
                metadata_path=None,
                frame_count=len(frames),
                fps=effective_fps,
                seed=config.inference.seed,
                model_id=config.inference.model_id,
                preprocess=preprocess,
                postprocess=postprocess_metadata,
                export=export_record,
                native_final_frame=native_final_frame,
            )
            manifest_path_hint = self._output_root / "manifests" / f"{stem}.json"
            metadata_payload = {
                "stage": "svd_native",
                "backend_id": "svd_native",
                "job_id": job_id,
                "run_id": self._output_root.name,
                "title": stem,
                "source_image_path": str(source_path),
                "video_path": str(video_path) if video_path else None,
                "video_paths": [str(video_path)] if video_path else [],
                "gif_path": str(gif_path) if gif_path else None,
                "gif_paths": [str(gif_path)] if gif_path else [],
                "frame_path_count": len(frame_paths),
                "thumbnail_path": str(thumbnail_path) if thumbnail_path else None,
                "fps": effective_fps,
                "frame_count": len(frames),
                "seed": config.inference.seed,
                "model_id": config.inference.model_id,
                "manifest_path": str(manifest_path_hint),
                "config": config.to_dict(),
            }
            portable_provenance_summary: dict[str, Any] | None = None
            if video_path is not None:
                try:
                    portable_provenance_summary = self._embed_portable_svd_provenance(
                        video_path=video_path,
                        public_metadata=metadata_payload,
                        source_image_path=source_path,
                        config=config,
                        result=result,
                        provenance_context=provenance_context,
                    )
                except PortableVideoProvenanceError as exc:
                    raise SVDExportError(f"SVD portable provenance export failed: {exc}") from exc

            self._ensure_not_cancelled(cancel_token, "native SVD manifest write")
            try:
                manifest_path = write_svd_run_manifest(
                    run_dir=self._output_root,
                    config=config,
                    result=result,
                    artifact_stem=stem,
                    portable_provenance_summary=portable_provenance_summary,
                    before_write=lambda path: self._track_output(
                        path, owned_outputs, output_existence
                    ),
                )
            except SVDExportError:
                raise
            except Exception as exc:
                raise SVDExportError(f"SVD manifest export failed: {exc}") from exc
            self._track_output(manifest_path, owned_outputs, output_existence)
            self._ensure_not_cancelled(cancel_token, "native SVD artifact completion")
            try:
                if gif_path is not None:
                    write_video_container_metadata(gif_path, metadata_payload)
            except SVDExportError:
                raise
            except Exception as exc:
                raise SVDExportError(f"SVD container metadata export failed: {exc}") from exc
            logger.info(
                "[SVD] complete video=%s gif=%s frame_files=%s preview=%s manifest=%s",
                result.video_path.name if result.video_path else None,
                result.gif_path.name if result.gif_path else None,
                len(result.frame_paths),
                result.thumbnail_path.name if result.thumbnail_path else None,
                manifest_path.name,
            )
            self._emit_status(stage_detail="complete", progress=1.0)
            return SVDResult(
                source_image_path=result.source_image_path,
                video_path=result.video_path,
                gif_path=result.gif_path,
                frame_paths=result.frame_paths,
                thumbnail_path=result.thumbnail_path,
                metadata_path=manifest_path,
                frame_count=result.frame_count,
                fps=result.fps,
                seed=result.seed,
                model_id=result.model_id,
                preprocess=result.preprocess,
                postprocess=result.postprocess,
                export=result.export,
                native_final_frame=result.native_final_frame,
            )
        except Exception:
            self._remove_partial_outputs(owned_outputs)
            raise
        finally:
            self._close_frames(frames)
            self._service._release_runtime_memory()

    @staticmethod
    def _preprocess_provenance(preprocess: Any) -> dict[str, Any]:
        return {
            "source_dimensions": {
                "width": preprocess.original_width,
                "height": preprocess.original_height,
            },
            "prepared_dimensions": {
                "width": preprocess.target_width,
                "height": preprocess.target_height,
            },
            "resize_mode": preprocess.resize_mode,
            "was_resized": preprocess.was_resized,
            "was_padded": preprocess.was_padded,
            "was_cropped": preprocess.was_cropped,
        }

    def _embed_portable_svd_provenance(
        self,
        *,
        video_path: Path,
        public_metadata: Mapping[str, Any],
        source_image_path: Path,
        config: SVDConfig,
        result: SVDResult,
        provenance_context: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        media_hash_before_remux = compute_video_media_content_sha256(video_path)
        payload = build_svd_portable_provenance(
            source_image_path=source_image_path,
            job_id=str(public_metadata["job_id"]),
            run_id=str(public_metadata["run_id"]),
            model_id=result.model_id,
            seed=result.seed,
            frame_count=result.frame_count,
            fps=result.fps,
            config=config.to_dict(),
            preprocess=self._preprocess_provenance(result.preprocess),
            postprocess=result.postprocess,
            media_content_sha256=media_hash_before_remux,
            execution_context=provenance_context,
        )
        encoded = write_portable_svd_video_provenance(
            video_path=video_path,
            public_metadata=public_metadata,
            payload=payload,
        )
        media_hash_after_remux = compute_video_media_content_sha256(video_path)
        if media_hash_after_remux != media_hash_before_remux:
            raise PortableVideoProvenanceError(
                "MP4 metadata remux changed the video media-content hash"
            )
        verified = verify_portable_svd_video_media_content(video_path)
        if verified.status != "ok":
            raise PortableVideoProvenanceError(
                f"Portable SVD provenance media verification failed: {verified.error or verified.status}"
            )
        source = dict(payload["source"])
        return {
            "schema": payload["schema"],
            "encoding": encoded.mode,
            "payload_sha256": encoded.payload_sha256,
            "source_image_sha256": source["file_sha256"],
            "source_provenance_status": source["stable_new_provenance_status"],
            "video_media_content_sha256": media_hash_after_remux,
        }

    @staticmethod
    def _close_frames(frames: list) -> None:
        for frame in frames:
            close = getattr(frame, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    def _map_postprocess_status(self, status: dict[str, Any]) -> None:
        local_progress = max(0.0, min(1.0, float(status.get("progress", 0.0) or 0.0)))
        self._emit_status(
            stage_detail=str(status.get("stage_detail") or "").strip() or "postprocess",
            progress=0.6 + (local_progress * 0.25),
            current_step=int(status.get("current_step", 0) or 0),
            total_steps=int(status.get("total_steps", 0) or 0),
            eta_seconds=status.get("eta_seconds"),
        )

    def _map_inference_status(self, status: dict[str, Any]) -> None:
        total_steps = int(status.get("total_steps", 0) or 0)
        current_step = int(status.get("current_step", 0) or 0)
        if total_steps <= 0:
            return
        local_progress = max(0.0, min(1.0, float(status.get("progress", 0.0) or 0.0)))
        self._emit_status(
            stage_detail="inference",
            progress=0.25 + (local_progress * 0.55),
            current_step=current_step,
            total_steps=total_steps,
            eta_seconds=status.get("eta_seconds"),
        )

    @staticmethod
    def _ensure_not_cancelled(cancel_token: CancelToken | None, context: str) -> None:
        if cancel_token is not None:
            cancel_token.check_cancelled()

    @staticmethod
    def _track_output(
        path: str | Path,
        owned_outputs: list[Path],
        output_existence: dict[Path, bool],
    ) -> None:
        output_path = Path(path)
        if output_path in output_existence:
            return
        existed = output_path.exists()
        output_existence[output_path] = existed
        if not existed:
            owned_outputs.append(output_path)

    def _remove_partial_outputs(
        self,
        paths: list[Path],
    ) -> None:
        root = self._output_root.resolve()
        for path in paths:
            if not path.exists():
                continue
            try:
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    continue
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except Exception:
                logger.warning("[SVD] unable to remove partial output %s", path, exc_info=True)

    def _emit_status(
        self,
        *,
        stage_detail: str,
        progress: float,
        current_step: int = 0,
        total_steps: int = 0,
        eta_seconds: float | None = None,
    ) -> None:
        if self._status_callback is None:
            return
        try:
            self._status_callback(
                {
                    "stage_detail": stage_detail,
                    "progress": max(0.0, min(1.0, float(progress))),
                    "current_step": int(current_step),
                    "total_steps": int(total_steps),
                    "eta_seconds": eta_seconds,
                }
            )
        except Exception as exc:
            logger.warning("[SVD] status callback failed: %s", exc)
