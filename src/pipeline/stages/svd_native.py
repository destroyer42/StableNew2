"""The ``svd_native`` stage body of ``Pipeline``."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.controller.runtime_state import CancellationError
from src.pipeline.no_output_reason import exception_reason
from src.pipeline.stage_artifact_writer import attach_manifest_artifact
from src.video.motion.secondary_motion_provenance import extract_secondary_motion_summary

if TYPE_CHECKING:
    from src.pipeline.executor import Pipeline

# The executor's logger name: log records and their filters stay as they were.
logger = logging.getLogger("src.pipeline.executor")


def run_svd_native_stage(
    self: Pipeline,
    *,
    input_image_path: Path | None,
    stage_config: dict[str, Any],
    output_dir: Path,
    job_id: str,
    cancel_token: Any = None,
    context_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Run the native Stable Video Diffusion stage against an existing image."""

    try:
        self._ensure_not_cancelled(cancel_token, "svd_native stage start")
        if input_image_path is None:
            raise RuntimeError("svd_native stage requires an input image")

        from src.video.svd_config import SVDConfig
        from src.video.svd_runner import SVDRunner

        config = SVDConfig.from_dict(stage_config)
        self._emit_stage_start("svd_native", total_steps=4)

        def _on_svd_status(status: dict[str, Any]) -> None:
            self._emit_stage_detail_update(
                stage_name="svd_native",
                stage_detail=str(status.get("stage_detail") or "").strip() or None,
                progress=float(status.get("progress", 0.0) or 0.0),
                eta_seconds=status.get("eta_seconds"),
                current_step=int(status.get("current_step", 0) or 0),
                total_steps=int(status.get("total_steps", 0) or 0),
            )

        runner = SVDRunner(output_root=output_dir, status_callback=_on_svd_status)
        result = runner.run(
            source_image_path=input_image_path,
            config=config,
            job_id=job_id,
            cancel_token=cancel_token,
            provenance_context=context_metadata,
        )
        self._emit_stage_detail_update(
            stage_name="svd_native",
            stage_detail="complete",
            progress=1.0,
            current_step=0,
            total_steps=0,
        )

        output_paths = [str(path) for path in result.frame_paths]
        primary_path = None
        if result.video_path is not None:
            primary_path = str(result.video_path)
            output_paths = [primary_path]
        elif result.gif_path is not None:
            primary_path = str(result.gif_path)
            output_paths = [primary_path]
        elif output_paths:
            primary_path = output_paths[0]

        metadata: dict[str, Any] = {
            "stage": "svd_native",
            "path": primary_path,
            "output_paths": output_paths,
            "video_path": str(result.video_path) if result.video_path else None,
            "gif_path": str(result.gif_path) if result.gif_path else None,
            "frame_paths": [str(path) for path in result.frame_paths],
            "frame_count": result.frame_count,
            "fps": result.fps,
            "thumbnail_path": str(result.thumbnail_path) if result.thumbnail_path else None,
            "manifest_path": str(result.metadata_path) if result.metadata_path else None,
            "model_id": result.model_id,
            "seed": result.seed,
            "source_image_path": str(result.source_image_path),
            "postprocess": result.postprocess,
            "native_final_frame": getattr(result, "native_final_frame", None),
            "preprocess": {
                "source_path": str(result.preprocess.source_path),
                "prepared_path": str(result.preprocess.prepared_path),
                "original_width": result.preprocess.original_width,
                "original_height": result.preprocess.original_height,
                "target_width": result.preprocess.target_width,
                "target_height": result.preprocess.target_height,
                "resize_mode": result.preprocess.resize_mode,
                "was_resized": result.preprocess.was_resized,
                "was_padded": result.preprocess.was_padded,
                "was_cropped": result.preprocess.was_cropped,
            },
        }
        secondary_motion = (
            (result.postprocess or {}).get("secondary_motion")
            if isinstance(result.postprocess, dict)
            else None
        )
        if isinstance(secondary_motion, dict):
            metadata["secondary_motion"] = secondary_motion
            metadata["secondary_motion_summary"] = extract_secondary_motion_summary(
                {"secondary_motion": secondary_motion}
            )
        return attach_manifest_artifact(
            metadata,
            stage="svd_native",
            primary_path=primary_path or "",
            manifest_path=metadata["manifest_path"],
            output_paths=output_paths,
            thumbnail_path=metadata["thumbnail_path"],
            input_image_path=metadata["source_image_path"],
            artifact_type="video",
            job_id=job_id,
        )
    except CancellationError:
        raise
    except Exception as exc:
        from src.video.svd_errors import SVDError

        if isinstance(exc, SVDError):
            logger.error("svd_native stage failed: %s", exc)
            raise
        logger.error("svd_native stage failed: %s", exc)
        self._note_no_output("svd_native", f"stage failed: {exception_reason(exc)}")
        return None
