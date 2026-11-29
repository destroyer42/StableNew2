"""The controller's video actions: SVD, Video Workflow, Movie Clips and character training (CODE-HEALTH slice 6).

Moved out of ``AppController`` unchanged. ``AppController`` keeps a one-line forward for each public method until the
video tabs call this facade themselves (a later change). The facade holds no state: it reads the controller (its job
service, AppState, main window, presentation actions, log, thread helpers and the lazily built SVD and Video Workflow
controllers) at call time, and reaches its own sibling actions through the controller's forwards.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

from src.controller.submission_policy_v26 import SubmissionPolicy
from src.controller.svd_submission_service import (
    preview_folder_batch,
    submit_folder_batch,
    submit_single,
)
from src.pipeline.config_contract_v26 import (
    validate_svd_native_execution_config,
    validate_train_lora_execution_config,
)
from src.pipeline.training_njr_compiler import TrainingIntent, compile_training_intent
from src.video.history_media_projection import (
    history_image_path,
    history_video_bundle,
    latest_history_image_path,
    latest_history_video_bundle,
)
from src.video.svd_history import project_recent_svd_history

logger = logging.getLogger(__name__)


def _load_svd_manifest_payload(manifest_paths: Iterable[str]) -> dict[str, Any]:
    for manifest_path in manifest_paths:
        path = Path(str(manifest_path or "")).expanduser()
        if not path.exists() or not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001, S110, S112 - an unreadable manifest is skipped for the next one
            continue
        if isinstance(payload, dict):
            return payload
    return {}


class VideoActions:
    """The video entry points the SVD, Video Workflow, Movie Clips, character training and history tabs use."""

    def __init__(self, host: Any) -> None:
        self._host = host

    def on_build_movie_clip(
        self,
        image_paths: list[Any],
        settings: dict[str, Any],
        on_complete: Any = None,
        on_error: Any = None,
    ) -> None:
        """Queue a Movie Clips assembly. Admission runs off the GUI thread; the queue runs the job.

        Calls on_complete(job_id) or on_error(reason) on the GUI thread.
        """
        from src.controller.movie_clips_submission_service import MovieClipsSubmissionService

        MovieClipsSubmissionService(
            job_service=getattr(self._host, "job_service", None),
            output_dir=self._host.output_dir or "output",
            spawn=self._host._spawn_tracked_thread,
            dispatch=self._host._run_in_gui_thread,
        ).submit_in_background(
            list(image_paths), dict(settings), on_complete=on_complete, on_error=on_error
        )

    def get_supported_svd_models(
        self,
        *,
        cache_dir: str | None = None,
        local_files_only: bool = False,
    ) -> list[str]:
        from src.video.svd_models import get_default_svd_model_id, get_svd_model_options

        supported = list(
            get_svd_model_options(cache_dir=cache_dir, local_files_only=local_files_only)
        )
        default_model = get_default_svd_model_id()
        return (
            [default_model, *[model_id for model_id in supported if model_id != default_model]]
            if default_model in supported
            else supported
        )

    def build_svd_defaults(self) -> dict[str, Any]:
        return cast(
            "dict[str, Any]", self._host._get_svd_controller().build_default_config().to_dict()
        )

    def build_character_training_defaults(self) -> dict[str, Any]:
        current_config = getattr(getattr(self._host, "app_state", None), "current_config", None)
        base_model = str(getattr(current_config, "model_name", "") or "").strip()
        return {
            "character_name": "",
            "image_dir": "",
            "output_dir": str(Path("data") / "embeddings"),
            "epochs": 100,
            "learning_rate": 0.0001,
            "base_model": base_model,
            "trigger_phrase": "",
            "rank": 16,
            "network_alpha": 16,
            "trainer_command": os.environ.get("STABLENEW_TRAIN_LORA_COMMAND", ""),
        }

    def submit_character_training_job(self, form_data: dict[str, Any]) -> str:
        if not self._host.job_service:
            raise RuntimeError("Job service not available")

        train_lora_config = validate_train_lora_execution_config(form_data)
        character_name = str(train_lora_config.get("character_name") or "").strip()
        character_key = (
            "".join(ch.lower() if ch.isalnum() else "-" for ch in character_name).strip("-")
            or "character"
        )
        execution_config = {
            "train_lora": dict(train_lora_config),
            "pipeline": {
                "train_lora_enabled": bool(train_lora_config.get("enabled", True)),
            },
            "metadata": {
                "job_type": "train_lora",
                "character_name": character_name,
            },
        }
        njr = compile_training_intent(
            TrainingIntent(
                config=execution_config,
                character_name=character_name,
                character_key=character_key,
                output_dir=str(train_lora_config.get("output_dir") or "output"),
            )
        )
        job_ids = self._host.job_service.submit_njrs([njr], SubmissionPolicy())
        if not job_ids:
            raise RuntimeError("Character training job was not enqueued.")
        job_id = job_ids[0]
        self._host._append_log(
            f"[train_lora] Queued character training job {job_id} for {character_name}"
        )
        return cast("str", job_id)

    def validate_svd_source_image(self, path: str | Path) -> tuple[bool, str | None]:
        return cast(
            "tuple[bool, str | None]", self._host._get_svd_controller().validate_source_image(path)
        )

    def get_svd_postprocess_capabilities(
        self,
        form_data: dict[str, Any] | None = None,
        *,
        source_image_path: str | Path | None = None,
    ) -> dict[str, dict[str, object]]:
        controller = self._host._get_svd_controller()
        validated_form_data = (
            validate_svd_native_execution_config(form_data) if isinstance(form_data, dict) else None
        )
        config = (
            controller.build_svd_config(validated_form_data)
            if isinstance(validated_form_data, dict)
            else None
        )
        capabilities = controller.get_postprocess_capabilities(config)
        if config is not None:
            capabilities["admission"] = controller.get_preflight(
                config, source_image_path=source_image_path
            )
        return cast("dict[str, dict[str, object]]", capabilities)

    def submit_svd_job(self, *, source_image_path: str | Path, form_data: dict[str, Any]) -> str:
        job_id = submit_single(self._host._get_svd_controller(), source_image_path, form_data)
        self._host.sync_queue_state_after_direct_submission()
        self._host._append_log(
            f"[svd] Queued SVD Img2Vid job {job_id} for {Path(source_image_path).name}"
        )
        return job_id

    def preview_svd_folder_batch(self, *, folder_path: str | Path) -> dict[str, object]:
        return preview_folder_batch(self._host._get_svd_controller(), folder_path)

    def submit_svd_folder_batch(
        self,
        *,
        folder_path: str | Path,
        form_data: dict[str, Any],
        match_source_aspect: bool,
    ) -> list[str]:
        job_ids = submit_folder_batch(
            self._host._get_svd_controller(), folder_path, form_data, match_source_aspect
        )
        self._host.sync_queue_state_after_direct_submission()
        self._host._append_log(
            f"[svd] Queued {len(job_ids)} SVD folder jobs from {Path(folder_path).name}"
        )
        return job_ids

    def sync_queue_state_after_direct_submission(self) -> None:
        try:
            self._host._refresh_app_state_queue()
        except Exception as exc:  # noqa: BLE001, S110, S112 - a queue refresh failure is logged; the job is queued
            logger.debug("Direct submission queue refresh failed: %s", exc)
        app_state = getattr(self._host, "app_state", None)
        flush_now = getattr(app_state, "flush_now", None)
        if callable(flush_now):
            try:
                flush_now()
            except Exception as exc:  # noqa: BLE001, S110, S112 - a flush failure is logged; the job is queued
                logger.debug("Direct submission app_state flush failed: %s", exc)

    def get_latest_output_image_path(self) -> str | None:
        app_state = getattr(self._host, "app_state", None)
        history_items = list(getattr(app_state, "history_items", []) or [])
        return latest_history_image_path(history_items)

    def get_latest_video_output_bundle(self) -> dict[str, Any] | None:
        app_state = getattr(self._host, "app_state", None)
        history_items = list(getattr(app_state, "history_items", []) or [])
        return latest_history_video_bundle(history_items)

    def send_image_to_svd(self, image_path: str | Path) -> str:
        path = Path(image_path)
        if not path.exists():
            raise FileNotFoundError(f"SVD source image does not exist: {path}")
        main_window = self._host._require_main_window()
        svd_tab = getattr(main_window, "svd_tab", None)
        if svd_tab is None:
            raise RuntimeError("SVD tab is not available")
        notebook = getattr(main_window, "center_notebook", None)
        if notebook is not None:
            try:
                notebook.select(svd_tab)
            except Exception:  # noqa: BLE001, S110, S112 - a tab that cannot be selected still receives the source
                pass
        setter = getattr(svd_tab, "set_source_image_path", None)
        if not callable(setter):
            raise RuntimeError("SVD tab does not support source handoff")
        setter(str(path), status_message=f"Loaded into SVD tab: {path.name}")
        self._host._append_log(f"[svd] Routed image to SVD tab: {path.name}")
        return str(path)

    def get_video_workflow_specs(self) -> list[dict[str, Any]]:
        return cast(
            "list[dict[str, Any]]", self._host.get_video_workflow_controller().list_workflow_specs()
        )

    def build_video_workflow_defaults(self) -> dict[str, Any]:
        return cast(
            "dict[str, Any]", self._host.get_video_workflow_controller().build_default_form_state()
        )

    def submit_video_workflow_job(
        self,
        *,
        source_image_path: str | Path,
        form_data: dict[str, Any],
    ) -> str:
        controller = self._host.get_video_workflow_controller()
        job_id = controller.submit_video_workflow_job(
            source_image_path=source_image_path,
            form_data=form_data,
        )
        self._host.sync_queue_state_after_direct_submission()
        self._host._append_log(
            f"[video_workflow] Queued workflow '{form_data.get('workflow_id', '')}' job {job_id} "
            f"for {Path(source_image_path).name}"
        )
        return cast("str", job_id)

    def send_image_to_video_workflow(
        self, image_path: str | Path, lineage: dict[str, str] | None = None
    ) -> str:
        path = Path(image_path)
        if not path.exists():
            raise FileNotFoundError(f"Video workflow source image does not exist: {path}")
        self._host._require_presentation_actions().image_to_video_workflow(
            image_path=str(path),
            status_message=f"Loaded into Video Workflow tab: {path.name}",
            lineage=lineage,
        )
        self._host._append_log(f"[video_workflow] Routed image to Video Workflow tab: {path.name}")
        return str(path)

    def send_history_job_image_to_svd(self, job_id: str) -> str:
        entry = self._host._get_history_entry_by_job_id(job_id)
        if entry is None:
            raise ValueError(f"History job not found: {job_id}")
        image_path = history_image_path(entry)
        if image_path is None:
            raise ValueError(f"History job {job_id} has no image output available for SVD")
        return cast("str", self._host.send_image_to_svd(image_path))

    def send_history_job_image_to_video_workflow(self, job_id: str) -> str:
        entry = self._host._get_history_entry_by_job_id(job_id)
        if entry is None:
            raise ValueError(f"History job not found: {job_id}")
        bundle = history_video_bundle(entry)
        if bundle:
            best_path = self._host._require_presentation_actions().bundle_to_video_workflow(
                bundle=dict(bundle),
                status_message="Loaded video output into Video Workflow tab.",
            )
            if best_path:
                self._host._append_log(
                    f"[video_workflow] Routed video history output to Video Workflow tab: {Path(best_path).name}"
                )
                return str(best_path)

        image_path = history_image_path(entry)
        if image_path is None:
            raise ValueError(
                f"History job {job_id} has no usable image or video output available for Video Workflow"
            )
        # The image is this job's own artifact, so the job is its trustworthy parent.
        return cast(
            "str",
            self._host.send_image_to_video_workflow(image_path, {"source_job_id": str(job_id)}),
        )

    def send_history_job_to_movie_clips(self, job_id: str) -> str:
        entry = self._host._get_history_entry_by_job_id(job_id)
        if entry is None:
            raise ValueError(f"History job not found: {job_id}")
        actions = self._host._require_presentation_actions()

        bundle = history_video_bundle(entry)
        if bundle:
            actions.bundle_to_movie_clips(
                bundle=dict(bundle),
                status_message="Loaded history output into Movie Clips.",
            )
            primary_path = str(bundle.get("primary_path") or "")
            suffix = f": {Path(primary_path).name}" if primary_path else ""
            self._host._append_log(f"[movie_clips] Routed history output to Movie Clips{suffix}")
            return primary_path

        image_path = history_image_path(entry)
        if image_path is None:
            raise ValueError(f"History job {job_id} has no usable output available for Movie Clips")

        actions.image_to_movie_clips(
            image_path=image_path,
            status_message=f"Loaded {Path(image_path).name} into Movie Clips.",
        )
        self._host._append_log(
            f"[movie_clips] Routed image to Movie Clips: {Path(image_path).name}"
        )
        return str(image_path)

    def clear_svd_model_cache(self, model_id: str | None = None) -> None:
        controller = self._host._get_svd_controller()
        clearer = getattr(controller, "clear_model_cache", None)
        if not callable(clearer):
            raise RuntimeError("SVD cache controls are not available")
        clearer(model_id=model_id)
        if model_id:
            self._host._append_log(f"[svd] Cleared loaded SVD model cache for {model_id}")
        else:
            self._host._append_log("[svd] Cleared all loaded SVD model caches")

    def open_path_in_file_browser(self, path: str | Path) -> None:
        candidate = Path(path)
        if not candidate.exists():
            candidate = candidate.parent
        if os.name == "nt":
            os.startfile(str(candidate))  # type: ignore[attr-defined]  # Windows only, guarded by os.name
            return
        if sys.platform == "darwin":
            subprocess.run(["open", str(candidate)], check=False)
            return
        subprocess.run(["xdg-open", str(candidate)], check=False)

    def get_recent_svd_history(self, limit: int = 25) -> list[dict[str, Any]]:
        app_state = getattr(self._host, "app_state", None)
        history_items = list(getattr(app_state, "history_items", []) or [])
        return project_recent_svd_history(
            history_items, limit=limit, read_manifest=_load_svd_manifest_payload
        )
