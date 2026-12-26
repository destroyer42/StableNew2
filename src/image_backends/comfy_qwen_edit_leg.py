"""QWEN-EDIT-APP: the Qwen-Image-Edit-2511 leg of the Comfy image backend (a mixin of ``ComfyImageBackend``).

Fixed, fail-closed sequence, the same lease, runtime, keep-warm, dispatch and release as the Klein edit: validate, check the
source picture and the files, lease the runtime, probe the nodes, then one ComfyUI request. Nothing here loads a model.
"""

from __future__ import annotations

import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from src.image_backends import comfy_warm_reuse
from src.image_backends.comfy_image_readiness import evaluate_floors
from src.image_backends.comfy_klein_edit import KleinReference
from src.image_backends.comfy_qwen_edit import (
    QWEN_EDIT_GRAPH,
    QWEN_EDIT_STAGES,
    QwenEditPlan,
    QwenEditProfile,
    QwenEditProfileError,
    build_edit_graph,
    check_qwen_edit_installation,
    frozen_qwen_edit_profile,
    probe_qwen_edit_graph,
    qwen_edit_setting,
    qwen_edit_source,
    resolve_qwen_edit_plan,
    verify_edit_setting,
    verify_edit_source,
)
from src.image_backends.comfy_warm_reuse import JobTimings
from src.image_backends.forge_klein_profile import MODE_SINGLE_REFERENCE_EDIT, _model_key
from src.image_backends.image_backend_types import ImageExecutionRequest, ImageExecutionResult
from src.image_backends.qwen_edit_graph import SAVE_NODE_ID, graph_digest
from src.utils.reused_model import MODEL_CHOICE_KEY, model_choice_of
from src.video.comfy_healthcheck import read_system_stats


class QwenEditLegMixin:
    """Methods of the Qwen edit leg; they use the backend's runtime, history, upload and publish helpers."""

    def _validate_qwen_edit_request(
        self, request: ImageExecutionRequest
    ) -> tuple[QwenEditProfile, KleinReference, QwenEditPlan]:
        profile = frozen_qwen_edit_profile(request.backend_options)
        if profile is None or _model_key(str(request.selected_model or "")) != _model_key(
            profile.model_name
        ):
            raise QwenEditProfileError(
                "The Qwen edit requires its exact frozen model; StableNew never switches between models"
            )
        if (request.stage_name,) != QWEN_EDIT_STAGES:
            raise QwenEditProfileError(f"{profile.display_name} only edits one existing picture")
        source = qwen_edit_source(
            profile,
            request.stage_config,
            input_paths=[request.input_image_path] if request.input_image_path else [],
            prompt=str(request.prompt or ""),
            negative=str(request.negative_prompt or ""),
        )
        plan = resolve_qwen_edit_plan(
            profile,
            source,
            seed=request.seed,
            images=request.image_count,
            rng=getattr(self, "_rng", None),
        )
        if (request.width, request.height) not in ((None, None), (plan.width, plan.height)):
            raise QwenEditProfileError(
                f"{profile.display_name} makes this edit at {plan.width}x{plan.height}, "
                f"not {request.width}x{request.height}"
            )
        return profile, source, plan

    def _execute_qwen_edit(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> ImageExecutionResult | None:
        from src.image_backends.comfy_image_backend import (
            ComfyImageUnavailable,
            _cancelled,
            _name_memory_warning,
            _raise_cancelled,
        )

        profile, source, plan = self._validate_qwen_edit_request(request)
        verify_edit_source(source)
        setting = qwen_edit_setting(request.stage_config)
        verify_edit_setting(setting)
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} started")
        timings = JobTimings()
        with timings.part("installation"):
            installation = (
                self._installation(profile)  # type: ignore[attr-defined]
                if self._installation is not None  # type: ignore[attr-defined]
                else check_qwen_edit_installation(profile, verify_sha256=True)
            )
        if not installation.ready:
            raise ComfyImageUnavailable(
                f"{profile.display_name} is not installed: {installation.summary}"
            )
        warm_key = (self.backend_id, profile.profile_id)  # type: ignore[attr-defined]
        with timings.part("lease"):
            claim, transition = self._claim_and_prepare(warm_key)  # type: ignore[attr-defined]
        evidence: dict[str, Any] = {
            "installation": {
                "paths": dict(installation.paths),
                "sha256_verified": installation.sha256_verified,
            },
            "lease": transition.to_dict(),
            "mode": MODE_SINGLE_REFERENCE_EDIT,
            "source": {"name": source.name, **source.to_dict()},
        }
        if setting is not None:
            evidence["setting"] = {"name": setting.name, **setting.to_dict()}
        try:
            result = self._execute_qwen_edit_on_runtime(
                pipeline, request, profile, source, plan, evidence, timings, warm_runtime=claim.warm
            )
        except BaseException as exc:
            _name_memory_warning(exc, evidence, request)
            self._release_owned_runtime()  # type: ignore[attr-defined]
            raise
        return self._hold_after_success(result, claim, warm_key)  # type: ignore[attr-defined,no-any-return]

    def _execute_qwen_edit_on_runtime(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        profile: QwenEditProfile,
        source: KleinReference,
        plan: QwenEditPlan,
        evidence: dict[str, Any],
        timings: JobTimings,
        *,
        warm_runtime: bool,
    ) -> ImageExecutionResult:
        from src.image_backends.comfy_image_backend import ComfyImageUnavailable, _safe_component
        from src.video.comfy_workflow_backend import _actual_runtime_identity

        with timings.part("runtime_ready"):
            base_url = self._ensure_owned_runtime(profile.display_name, warm=warm_runtime)  # type: ignore[attr-defined]
        client = self._client(base_url)  # type: ignore[attr-defined]
        with timings.part("object_info"):
            info, reused = comfy_warm_reuse.object_info(
                client,
                warm=warm_runtime,
                pid=self._owned_running_pid(),  # type: ignore[attr-defined]
                paths=evidence["installation"]["paths"].values(),
            )
        evidence["object_info_reused"] = reused
        problems = probe_qwen_edit_graph(profile, info)
        if problems:
            raise ComfyImageUnavailable(
                f"{profile.display_name} cannot run on this ComfyUI: " + "; ".join(problems)
            )
        with timings.part("system_stats"):
            system_stats = read_system_stats(client, self._process_manager, request.cancel_token)  # type: ignore[attr-defined]
        evidence["floors"] = evaluate_floors(profile, system_stats, resident_model_ok=warm_runtime)
        self._emit_memory_warning(pipeline, request, evidence["floors"]["warnings"])  # type: ignore[attr-defined]
        evidence["actual_runtime"] = _actual_runtime_identity(system_stats)
        job_part = _safe_component(request.job_id, "job")
        name_part = _safe_component(request.image_name, "img2img")
        with timings.part("upload"):
            setting = qwen_edit_setting(request.stage_config)
            pictures = (source,) if setting is None else (source, setting)
            image, *others = self._upload_klein_references(client, pictures)  # type: ignore[attr-defined]
        evidence["source"]["comfy_name"] = image
        if others:
            evidence["setting"]["comfy_name"] = others[0]
        prompt_graph = build_edit_graph(
            profile,
            prompt=str(request.prompt).strip(),
            image=image,
            setting=others[0] if others else None,
            width=plan.width,
            height=plan.height,
            seed=plan.seed,
            filename_prefix=f"stablenew/{job_part}/{name_part}",
        )
        with timings.part("generate"):
            returned_id, prompt_id, entry = self._queue_and_wait(  # type: ignore[attr-defined]
                pipeline,
                request,
                client,
                profile,
                prompt_graph,
                QWEN_EDIT_GRAPH.reference(),
                job_part,
            )
        job_dir = Path(tempfile.mkdtemp(prefix="stablenew-comfy-image-", dir=self._temp_root))  # type: ignore[attr-defined]
        try:
            with timings.part("download"):
                picture = self._fetch_output(client, entry, job_dir, save_node=SAVE_NODE_ID)  # type: ignore[attr-defined]
            with timings.part("publish"):
                result = self._publish_qwen_edit(
                    request,
                    profile,
                    plan,
                    picture,
                    {
                        **evidence,
                        "prompt_id": returned_id,
                        "requested_prompt_id": prompt_id,
                        "submitted_graph_sha256": graph_digest(prompt_graph),
                        "timings_ms": dict(timings.ms),  # all but the publish that writes this
                    },
                )
            result.backend_metadata["timings_ms"] = dict(timings.ms)
            result.diagnostic_payload["timings_ms"] = dict(timings.ms)
            return result
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _publish_qwen_edit(
        self,
        request: ImageExecutionRequest,
        profile: QwenEditProfile,
        plan: QwenEditPlan,
        picture: Path,
        evidence: dict[str, Any],
    ) -> ImageExecutionResult:
        target, manifest_path, run_dir, base_name = self._prepare_target(  # type: ignore[attr-defined]
            request, picture, (plan.width, plan.height)
        )
        metadata: dict[str, Any] = {
            "name": target.stem,
            "stage": request.stage_name,
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "job_id": request.job_id,
            "image_backend_id": self.backend_id,  # type: ignore[attr-defined]
            "model": profile.model_name,
            "model_profile": profile.reference(),
            "model_identity": {"files": {a.filename: a.sha256 for a in profile.assets}},
            "original_prompt": request.prompt,
            "final_prompt": str(request.prompt).strip(),
            "original_negative_prompt": "",
            "final_negative_prompt": "",
            "input_image": str(request.input_image_path),
            "path": str(target),
            "output_path": str(target),
            "seed": plan.seed,
            "actual_seed": plan.seed,
            "requested_seed": plan.requested_seed if plan.requested_seed is not None else -1,
            "all_seeds": [plan.seed],
            "comfy_qwen_edit": {
                "graph": QWEN_EDIT_GRAPH.reference(),
                "licence": profile.licence,
                "qualification_status": profile.qualification_status,
                "steps": profile.steps,
                "cfg_scale": profile.cfg_scale,
                "width": plan.width,
                "height": plan.height,
                **evidence,
            },
            "config": {
                "model": profile.model_name,
                "steps": profile.steps,
                "cfg_scale": profile.cfg_scale,
                "width": plan.width,
                "height": plan.height,
                "sampler_name": profile.sampler,
                "scheduler": profile.scheduler,
                "seed": plan.seed,
            },
            "expected_images": 1,
            "returned_images": 1,
            "saved_images": 1,
            "partial_success": False,
        }
        names = model_choice_of(request.context_metadata.get("provenance"))
        if names is not None:
            metadata[MODEL_CHOICE_KEY] = names
        return self._finish_publish(  # type: ignore[attr-defined,no-any-return]
            request,
            picture,
            target,
            manifest_path,
            run_dir,
            base_name,
            metadata,
            {
                "backend_id": self.backend_id,  # type: ignore[attr-defined]
                "executor": "comfy_image_backend",
                "model_profile": profile.reference(),
                "graph": QWEN_EDIT_GRAPH.reference(),
                "prompt_id": evidence.get("prompt_id"),
            },
        )
