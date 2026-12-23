"""The finishing steps of a ComfyUI video job: upscale, deflicker, smoothing, trim/loop (VID-FINISH, VIDEO-13A).

A part of ``ComfyWorkflowVideoBackend``, kept here so that module does not grow. The graphs and pins live in
``seedvr2_upscale`` and ``comfy_finishing_passes``; this is what runs them inside the one ``video_workflow`` stage.
"""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from src.controller.runtime_state import CancellationError
from src.utils.memory_warnings import append_memory_warning
from src.video.after_clip import STEP_WARNINGS_KEY, StepGuard, clip_is_usable, retry_file_in_use
from src.video.clip_audio import clip_has_sound, restore_sound
from src.video.clip_finishing import (
    FINISHING_KEY,
    UPSCALE_SEEDVR2,
    finish_video_file,
    normalize_finishing,
)
from src.video.comfy_api_client import ComfyApiClient
from src.video.comfy_finishing_passes import (
    DEFLICKER_PASS,
    FILM_METHOD,
    FILM_PASS,
    RELAYVSR_PASS,
    build_deflicker_prompt,
    build_film_prompt,
    build_relayvsr_prompt,
    checked_deflicker,
    checked_detail,
    pass_install_issues,
    pass_refusal,
    requested_passes,
    require_frozen_pass,
)
from src.video.comfy_healthcheck import read_system_stats
from src.video.comfy_process_manager import build_default_comfy_process_config
from src.video.comfy_progress import progress_socket, prompt_progress
from src.video.frames_out import FramesOutRecord, frames_output_fps, natural_frame_order
from src.video.seedvr2_upscale import HISTORY_TIMEOUT_SECONDS as UPSCALE_HISTORY_TIMEOUT_SECONDS
from src.video.seedvr2_upscale import WORK_DIR_SUFFIX as UPSCALE_WORK_DIR_SUFFIX
from src.video.seedvr2_upscale import (
    build_upscale_prompt,
    encode_lossless_input,
    require_frozen_upscale,
    upscale_install_issues,
    upscale_readiness_spec,
    upscale_refusal,
    upscale_size_issue,
    upscale_size_warning_text,
)
from src.video.svd_errors import SVDExportError
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_export import export_image_sequence_video
from src.video.video_interpolation import (
    VideoInterpolationRequest,
    VideoInterpolationResult,
    interpolate_frame_files,
    interpolate_video_file,
    normalize_interpolation_request,
)
from src.video.workflow_frame_count import interpolation_source_fps

logger = logging.getLogger(__name__)

# VID-FINISH: how long the VRAM check before the upscale waits for ComfyUI to finish unloading.
UPSCALE_UNLOAD_WAIT_SECONDS = 30.0

UPSCALE_UNLOAD_POLL_SECONDS = 1.0


def _mapping_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _expected_frame_count(stage_config: Mapping[str, Any]) -> int | None:
    """The frame count frozen at admission, when the job has one."""

    try:
        count = int(stage_config.get("frame_count") or 0)
    except (TypeError, ValueError):
        return None
    return count or None


def _supersede_clip(outputs: Mapping[str, Any], clip: str) -> dict[str, Any]:
    """``clip`` becomes the authoritative output; the one it was made from is kept as retained."""

    return {
        **outputs,
        "retained_paths": [*(outputs.get("retained_paths") or ()), str(outputs["video_path"])],
        "primary_path": clip,
        "output_paths": [clip, *outputs["output_paths"]],
        "video_path": clip,
        "video_paths": [clip, *outputs["video_paths"]],
    }


def _is_cancelled(cancel_token: Any) -> bool:
    checker = getattr(cancel_token, "is_cancelled", None)
    try:
        return bool(checker()) if callable(checker) else False
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        # A broken token must not abort a healthy generation.
        return False


def _raise_if_cancelled(cancel_token: Any, where: str) -> None:
    if _is_cancelled(cancel_token):
        raise CancellationError(f"Comfy workflow cancelled {where}")


def _add_memory_warning(exc: BaseException, warnings: Sequence[str], cancel_token: Any) -> None:
    """Warn, don't block: a job that ran after a low-memory warning and then failed names the warning.

    The exception keeps its type and traceback; only its message gains the warning, so a real
    out-of-memory error says what was low before the run. A cancellation is left as it is."""

    if isinstance(exc, CancellationError) or _is_cancelled(cancel_token):
        return
    append_memory_warning(exc, warnings)


def _upscale_size_warning(stage_config: Mapping[str, Any]) -> str | None:
    """VID-FINISH: a clip outside what the upscale's memory estimate covers is warned about, then upscaled."""

    target = _mapping_dict(
        _mapping_dict(stage_config.get("source_preparation")).get("target_dimensions")
    )
    issue = upscale_size_issue(
        int(target.get("width") or 0),
        int(target.get("height") or 0),
        _expected_frame_count(stage_config) or 0,
    )
    return upscale_size_warning_text(issue) if issue else None


class ComfyFinishingSteps:
    """Mixed into ``ComfyWorkflowVideoBackend``, which provides the runtime members named here."""

    _readiness: Any
    _history_timeout: float
    _resolve_process_manager: Callable[..., Any]
    _unload_owned_models: Callable[..., Any]
    _upload_image_for_load_image: Callable[..., Any]
    _emit_memory_warning: Callable[..., Any]
    _liveness_reporter: Callable[..., Any]
    _wait_for_history_entry: Callable[..., Any]
    _localize_comfy_outputs: Callable[..., Any]
    _resolve_output_paths: Callable[..., Any]
    _write_manifest: Callable[..., Path]

    def _record_clip(
        self,
        *,
        request: VideoExecutionRequest,
        provenance_extra: dict[str, Any],
        **manifest: Any,
    ) -> tuple[str, list[str]]:
        """Write the clip's record file: its path and the path list, both empty when it could not be written.

        VIDEO-POSTPROCESS-FAIL: the clip is written by now, so a record file held open is tried again and then
        warned about; the job keeps its clip."""

        try:
            path = retry_file_in_use(
                lambda: self._write_manifest(
                    request=request, provenance_extra=provenance_extra, **manifest
                ),
                request.cancel_token,
            )
        except OSError as exc:
            _raise_if_cancelled(request.cancel_token, "while the clip was recorded")
            logger.warning("The clip's record file could not be written: %s", exc)
            provenance_extra["manifest_error"] = f"{type(exc).__name__}: {exc}"[:500]
            provenance_extra[STEP_WARNINGS_KEY] = [
                *provenance_extra.get(STEP_WARNINGS_KEY, ()),
                "The clip's record file could not be written.",
            ]
            return "", []
        return str(path), [str(path)]

    def _require_finishing(self, spec: Any, stage_config: Mapping[str, Any]) -> bool:
        """VID-FINISH pre-dispatch checks; says whether the job runs a second model on ComfyUI after the clip."""

        finishing = normalize_finishing(stage_config.get(FINISHING_KEY))
        if finishing is not None and finishing.edits:
            interpolation_source_fps(spec, stage_config)
        seedvr2 = bool(
            finishing is not None
            and finishing.upscale
            and finishing.upscale_method == UPSCALE_SEEDVR2
        )
        passes = requested_passes(stage_config)
        if not seedvr2 and not passes:
            return False
        if seedvr2:
            require_frozen_upscale(stage_config[FINISHING_KEY]["upscale"])
            if frames_output_fps(spec) is None:
                raise ValueError("The SeedVR2 upscale needs a workflow that saves its frames.")
            size_warning = _upscale_size_warning(stage_config)
            if size_warning:
                logger.warning(
                    size_warning
                )  # warn, don't block: the upscale runs (owner, 2026-11-28)
        for finishing_pass, block in passes:
            require_frozen_pass(finishing_pass, block)
            if frames_output_fps(spec) is None:
                raise ValueError(
                    f"The {finishing_pass.title} needs a workflow that saves its frames."
                )
        manager = self._resolve_process_manager()
        config = (
            getattr(manager, "config", None) if manager else build_default_comfy_process_config()
        )
        if seedvr2:
            issues = upscale_install_issues(config)
            if issues:
                raise ValueError(upscale_refusal(issues))
        for finishing_pass, _block in passes:
            issues = pass_install_issues(finishing_pass, config)
            if issues:
                raise ValueError(pass_refusal(finishing_pass, issues))
        return True

    def _finish_clip(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        spec: Any,
        stage_config: Mapping[str, Any],
        resolved_outputs: dict[str, Any],
        frames_out_record: FramesOutRecord | None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Upscale, deflicker, smooth, then trim/loop the clip; return its outputs and what the manifest records.

        Each step makes a new file. The last one is the authoritative output; every earlier clip (the native one
        first) stays on disk and in the lists, recorded as retained, so it never reaches review, the phone gateway or
        Immich (owner decision 2026-11-26)."""

        smoothing = normalize_interpolation_request(stage_config.get("interpolation"))
        finishing = normalize_finishing(stage_config.get(FINISHING_KEY))
        upscaling = finishing is not None and finishing.upscale
        deflickering = finishing is not None and finishing.deflicker
        film = smoothing is not None and smoothing.method == FILM_METHOD
        records: dict[str, Any] = {}
        native = str(resolved_outputs.get("video_path") or "")
        if finishing is not None and not native:
            raise RuntimeError("The workflow made no video file to upscale, trim or loop.")
        stem = Path(native).stem if native else ""
        smooth_stem = stem
        output_dir = Path(request.output_dir)
        frames = list(resolved_outputs.get("frame_paths") or ())
        native_frames = list(frames)
        fps = 0
        comfy_passes = upscaling or deflickering or film
        work_dir = output_dir / f"{stem}{UPSCALE_WORK_DIR_SUFFIX}"
        if comfy_passes:
            fps = int(frames_output_fps(spec) or 0)

        def encode_passed_frames() -> dict[str, Any]:
            """The frames of the last pass become the clip (there is no smoothing to encode them)."""

            clip = export_image_sequence_video(
                image_paths=[Path(path) for path in frames],
                output_path=output_dir / f"{smooth_stem}.mp4",
                fps=fps,
                cancel_token=request.cancel_token,
                require_all_frames=True,
            )
            return _supersede_clip(resolved_outputs, str(clip))

        guard = StepGuard(
            native=native,
            records=records,
            check_cancel=lambda: _raise_if_cancelled(
                request.cancel_token, "while the clip was finished"
            ),
            say=lambda line: self._emit_memory_warning(pipeline, request, (line,)),
        )

        def encode_passes_or_keep() -> None:
            """Upscale/deflicker frames into a clip; if that fails the clip has neither, so neither is recorded."""

            nonlocal resolved_outputs
            encoded = guard.run(
                "encode_error",
                "The upscaled or deflickered frames could not be saved as a clip.",
                lambda: retry_file_in_use(encode_passed_frames, request.cancel_token),
            )
            if encoded is None:
                records.pop("upscale", None)
                records.pop("deflicker", None)
            else:
                resolved_outputs = encoded

        try:
            if upscaling:
                upscaled = guard.run(
                    "upscale_error",
                    "The clip was not upscaled.",
                    lambda: self._upscale_frames(
                        pipeline,
                        client,
                        request,
                        stage_config[FINISHING_KEY]["upscale"],
                        frames,
                        fps,
                        work_dir,
                    ),
                )
                if upscaled is None:
                    upscaling = False
                else:
                    frames, records["upscale"] = upscaled
                    smooth_stem = f"{stem}_upscaled"
            if deflickering:
                deflickered = guard.run(
                    "deflicker_error",
                    "The clip was not deflickered.",
                    lambda: self._deflicker_frames(
                        pipeline,
                        client,
                        request,
                        require_frozen_pass(
                            DEFLICKER_PASS, stage_config[FINISHING_KEY]["deflicker"]
                        ),
                        frames,
                        fps,
                        work_dir,
                        # The clip before the upscale is the steadier guide; without one the node guides itself.
                        guide_frames=native_frames if upscaling else None,
                    ),
                )
                if deflickered is None:
                    deflickering = False
                else:
                    frames, records["deflicker"] = deflickered
                    smooth_stem = f"{smooth_stem}_deflickered"
            if smoothing is None:
                if upscaling or deflickering:
                    encode_passes_or_keep()
            elif resolved_outputs.get("video_path"):

                def smooth() -> VideoInterpolationResult:
                    if film:
                        return self._film_frames(
                            pipeline,
                            client,
                            request,
                            smoothing,
                            frames,
                            fps,
                            work_dir,
                            output_dir / f"{smooth_stem}_smooth.mp4",
                        )
                    if frames_out_record is not None:
                        return interpolate_frame_files(
                            frame_paths=frames,
                            output_dir=request.output_dir,
                            stem=smooth_stem,
                            source_fps=interpolation_source_fps(spec, stage_config),
                            request=smoothing,
                            cancel_token=request.cancel_token,
                        )
                    return interpolate_video_file(
                        video_path=str(resolved_outputs["video_path"]),
                        output_dir=request.output_dir,
                        source_fps=interpolation_source_fps(spec, stage_config),
                        request=smoothing,
                        cancel_token=request.cancel_token,
                    )

                smoothed = guard.run(
                    "interpolation_error",
                    "The clip was not smoothed.",
                    lambda: retry_file_in_use(smooth, request.cancel_token),
                )
                if smoothed is None:
                    if upscaling or deflickering:
                        encode_passes_or_keep()
                else:
                    resolved_outputs = _supersede_clip(resolved_outputs, smoothed.video_path)
                    records["interpolation"] = smoothed.to_dict()
                    if film:
                        records["interpolation"].update(
                            method=FILM_METHOD,
                            pass_id=FILM_PASS.pass_id,
                            pass_version=FILM_PASS.version,
                        )
                    fps = int(smoothed.output_fps)
        finally:
            if comfy_passes:
                # A finishing model must not stay loaded, or the next job's VRAM check reads it as another
                # program's memory.
                self._unload_owned_models(client)
                shutil.rmtree(work_dir, ignore_errors=True)
        resolved_outputs = self._sound_and_edits(
            pipeline,
            request,
            guard,
            resolved_outputs,
            native=native,
            finishing=finishing,
            output_dir=output_dir,
            fps=lambda: fps or interpolation_source_fps(spec, stage_config),
        )
        if finishing is not None:
            records["native_video_path"] = native
        if warnings := guard.warnings:
            # A step failed: only a clip that exists and decodes may stand as the job's result.
            kept = str(resolved_outputs.get("video_path") or "")
            if not clip_is_usable(kept):
                raise RuntimeError(
                    f"{' '.join(warnings)} The clip itself is missing, empty or does not decode."
                )
            records[STEP_WARNINGS_KEY] = warnings
        # The one "has sound" record of the saved clip; left out when it cannot be told.
        if (heard := clip_has_sound(str(resolved_outputs.get("video_path") or ""))) is not None:
            records["has_sound"] = heard
        return resolved_outputs, records

    def _sound_and_edits(
        self,
        pipeline: Any,
        request: VideoExecutionRequest,
        guard: StepGuard,
        resolved_outputs: dict[str, Any],
        *,
        native: str,
        finishing: Any,
        output_dir: Path,
        fps: Callable[[], int],
    ) -> dict[str, Any]:
        """Give a remade clip the native sound, then trim/loop it; return the outputs that now stand."""

        made = str(resolved_outputs.get("video_path") or "")
        if native and made != native:
            # Upscale, deflicker and smoothing made a new picture from frames, which has no sound.
            left_out = restore_sound(native, made, request.cancel_token)
            if left_out is not None:
                guard.records["sound"] = left_out or "kept"
                if left_out:
                    logger.warning("%s: %s", Path(made).name, left_out)
                    self._emit_memory_warning(pipeline, request, (left_out,))
        if finishing is not None and finishing.edits:
            _raise_if_cancelled(request.cancel_token, "before the clip was trimmed or looped")
            source = str(resolved_outputs["video_path"])
            finished = guard.run(
                "finishing_error",
                "The clip was not trimmed or looped.",
                lambda: retry_file_in_use(
                    lambda: finish_video_file(
                        video_path=source,
                        output_path=output_dir / f"{Path(source).stem}_finished.mp4",
                        fps=fps(),
                        request=finishing,
                        cancel_token=request.cancel_token,
                    ),
                    request.cancel_token,
                ),
            )
            if finished is not None:
                resolved_outputs = _supersede_clip(resolved_outputs, finished.video_path)
                guard.records["finishing"] = finished.to_dict()
                if (finished.sound or "").startswith("left out"):
                    logger.warning(
                        "%s: the sound was %s", Path(finished.video_path).name, finished.sound
                    )
                    self._emit_memory_warning(
                        pipeline, request, (f"The sound was {finished.sound}",)
                    )
        return resolved_outputs

    def _upscale_frames(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        upscale: Mapping[str, Any],
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
    ) -> tuple[list[str], dict[str, Any]]:
        """The upscale pass on the same ComfyUI: lossless frames in, upscaled frames out (VID-FINISH).

        SeedVR2 unless the job froze RelayVSR (VIDEO-13A)."""

        relayvsr = upscale.get("pass_id") == RELAYVSR_PASS.pass_id
        if relayvsr:
            upscale = require_frozen_pass(RELAYVSR_PASS, upscale)
        else:
            upscale = require_frozen_upscale(upscale)
        label = RELAYVSR_PASS.title if relayvsr else "SeedVR2 upscale"
        token = request.cancel_token
        _raise_if_cancelled(token, "before the upscale")
        # The video workflow's models are still loaded, and Comfy counts almost none of them as PyTorch's
        # (VID-WARM-373), so they are unloaded first; the readiness warning then judges other programs' memory only.
        unloaded = self._unload_owned_models(client)
        deadline = time.monotonic() + (UPSCALE_UNLOAD_WAIT_SECONDS if unloaded else 0.0)
        while True:
            readiness = self._readiness.evaluate(
                upscale_readiness_spec(),
                system_stats=read_system_stats(
                    client, self._resolve_process_manager(), cancel_token=token
                ),
            )
            # Waiting for ComfyUI to free its models helps the upscale fit; below the threshold it then runs anyway.
            fits = readiness.ready and not readiness.vram_advisories
            if fits or time.monotonic() >= deadline:
                break
            _raise_if_cancelled(token, "while ComfyUI was unloading models")
            time.sleep(UPSCALE_UNLOAD_POLL_SECONDS)
        logger.info("%s resource readiness: %s", label, readiness.to_dict())
        if not readiness.ready:
            raise RuntimeError(f"The {label} is not resource-ready: {readiness.message}")
        # The size estimate is SeedVR2's alone.
        size_warning = None if relayvsr else _upscale_size_warning(request.stage_config or {})
        warnings = tuple(
            f"{label}: {text}" for text in (*readiness.memory_warnings, size_warning) if text
        )
        for text in warnings:
            logger.warning(text)
        self._emit_memory_warning(pipeline, request, warnings)

        def graph(video_name: str, _guide_name: str | None) -> dict[str, Any]:
            build = build_relayvsr_prompt if relayvsr else build_upscale_prompt
            extra = {}
            if relayvsr and (detail := checked_detail(upscale.get("detail"))) is not None:
                extra["detail"] = detail
            return build(
                video_name,
                seed=int(upscale["seed"]),
                filename_prefix=f"stablenew/upscale_{request.job_id or 'clip'}",
                **extra,
            )

        try:
            upscaled, prompt_id = self._run_frame_pass(
                pipeline,
                client,
                request,
                what="upscale",
                frames=frames,
                fps=fps,
                work_dir=work_dir,
                build_graph=graph,
            )
        except (OSError, RuntimeError, ValueError, SVDExportError) as exc:
            _add_memory_warning(exc, warnings, token)
            raise
        return upscaled, {
            **dict(upscale),
            "prompt_id": prompt_id,
            "frame_count": len(upscaled),
            "unloaded_models_first": unloaded,
            "resource_readiness": readiness.to_dict(),
            "memory_warnings": list(warnings),
        }

    def _deflicker_frames(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        block: Mapping[str, Any],
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
        *,
        guide_frames: Sequence[str] | None,
    ) -> tuple[list[str], dict[str, Any]]:
        """VIDEO-13A: the Deflicker pass; as many frames out as in."""

        _raise_if_cancelled(request.cancel_token, "before the deflicker")
        knobs = checked_deflicker(block)
        self._unload_owned_models(client)
        deflickered, prompt_id = self._run_frame_pass(
            pipeline,
            client,
            request,
            what="deflicker",
            frames=frames,
            fps=fps,
            work_dir=work_dir / "deflicker",
            guide_frames=guide_frames,
            build_graph=lambda video_name, guide_name: build_deflicker_prompt(
                video_name,
                guide_name=guide_name,
                filename_prefix=f"stablenew/deflicker_{request.job_id or 'clip'}",
                **knobs,
            ),
        )
        return deflickered, {
            **dict(block),
            "prompt_id": prompt_id,
            "frame_count": len(deflickered),
            "guided_by_source_frames": guide_frames is not None,
        }

    def _film_frames(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        smoothing: VideoInterpolationRequest,
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
        output_path: Path,
    ) -> VideoInterpolationResult:
        """VIDEO-13A: FILM on ComfyUI in place of RIFE, with RIFE's frame count and rate."""

        _raise_if_cancelled(request.cancel_token, "before the interpolation")
        multiplier = int(smoothing.multiplier or 0)
        if multiplier < 2:
            raise ValueError("The job has no frozen interpolation multiplier.")
        self._unload_owned_models(client)
        smoothed, _prompt_id = self._run_frame_pass(
            pipeline,
            client,
            request,
            what="FILM interpolation",
            frames=frames,
            fps=fps,
            work_dir=work_dir / "film",
            expected=(len(frames) - 1) * multiplier + 1,
            build_graph=lambda video_name, _guide_name: build_film_prompt(
                video_name,
                multiplier=multiplier,
                filename_prefix=f"stablenew/film_{request.job_id or 'clip'}",
            ),
        )
        # FILM stops at the last source frame; holding it gives the clip the length trim and loop were checked against.
        smoothed = [*smoothed, *[smoothed[-1]] * (multiplier - 1)]
        clip = export_image_sequence_video(
            image_paths=[Path(path) for path in smoothed],
            output_path=output_path,
            fps=fps * multiplier,
            cancel_token=request.cancel_token,
            require_all_frames=True,
        )
        return VideoInterpolationResult(
            source_video_path=str(Path(frames[0]).parent),
            video_path=str(clip),
            input_frame_count=len(frames),
            output_frame_count=len(smoothed),
            input_fps=fps,
            output_fps=fps * multiplier,
            multiplier=multiplier,
            model=FILM_PASS.files[0].name,
        )

    def _run_frame_pass(
        self,
        pipeline: Any,
        client: ComfyApiClient,
        request: VideoExecutionRequest,
        *,
        what: str,
        frames: Sequence[str],
        fps: int,
        work_dir: Path,
        build_graph: Callable[[str, str | None], dict[str, Any]],
        guide_frames: Sequence[str] | None = None,
        expected: int | None = None,
    ) -> tuple[list[str], str]:
        """One finishing graph on the owned ComfyUI: a lossless clip in, its frames out, and the prompt id."""

        token = request.cancel_token
        tag = work_dir.name if what != "upscale" else "upscale"
        unique = request.job_id or uuid.uuid4().hex

        def upload(source_frames: Sequence[str], folder: Path, name: str) -> str:
            source = encode_lossless_input(
                source_frames, folder, fps=fps, name=name, cancel_token=token
            )
            return str(self._upload_image_for_load_image(client, str(source.resolve()), {}))

        uploaded = upload(frames, work_dir, f"stablenew_{tag}_{unique}")
        guide = (
            None
            if guide_frames is None
            else upload(guide_frames, work_dir / "guide", f"stablenew_{tag}_guide_{unique}")
        )
        graph = build_graph(uploaded, guide)
        client_id = str(request.job_id or f"stablenew-{uuid.uuid4().hex}")
        report = self._liveness_reporter(pipeline, request)
        with progress_socket(client, client_id, report) as stream:
            _raise_if_cancelled(token, f"before the {what} was queued")
            # Not retried, like the workflow's own prompt: an unknown dispatch may already be running.
            response = client.queue_prompt({"prompt": graph, "client_id": client_id})
            prompt_id = str(response.get("prompt_id") or "").strip()
            if not prompt_id:
                raise RuntimeError(f"Comfy queue response for the {what} did not include prompt_id")
            history = self._wait_for_history_entry(
                client,
                prompt_id=prompt_id,
                report_liveness=report,
                progress=prompt_progress(stream, prompt_id, graph),
                timeout=max(self._history_timeout, UPSCALE_HISTORY_TIMEOUT_SECONDS),
                cancel_token=token,
            )
        output_dir = work_dir / "output"
        history = self._localize_comfy_outputs(client, history, output_dir, cancel_token=token)
        outputs = self._resolve_output_paths(
            history_entry=history, compiled_outputs={"output_dir": str(output_dir)}
        )
        made = [str(path) for path in natural_frame_order(outputs["frame_paths"])]
        wanted = len(frames) if expected is None else expected
        if len(made) != wanted:
            raise RuntimeError(
                f"The {what} returned {len(made)} frames for {wanted}; the clip was not replaced."
            )
        return made, prompt_id
