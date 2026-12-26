"""COMFY-ZIMAGE-LEG: the Z-Image Turbo leg of the Comfy image backend (a mixin of ``ComfyImageBackend``).

Text to image, and image to image on one existing picture. The face pass is the shared one (``comfy_face_pass_leg``) with
Z-Image's engine (``comfy_zimage_face_pass``).

The same fixed, fail-closed sequence, lease, runtime, dispatch and release as the Klein leg: validate, check the files and
the LoRA pins by hash, lease the runtime, probe the nodes, one ComfyUI request for the picture. Never a fallback to Forge.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterable, Mapping
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

from src.conditioning.openpose_snapshot import FrozenOpenPose
from src.image_backends import comfy_warm_reuse, comfy_zimage_pose
from src.image_backends.comfy_image_readiness import evaluate_floors, listed_option
from src.image_backends.comfy_qwen_image_lora import strip_lora_tags
from src.image_backends.comfy_sdxl_assets import SdxlAssetError, SdxlAssetResolver
from src.image_backends.comfy_sdxl_img2img import (
    ADETAILER,
    IMG2IMG,
    InputPicture,
    img2img_start_step,
    inspect_input_picture,
    stage_settings,
    upload_input_picture,
)
from src.image_backends.comfy_seed_variation import (
    record_seed_variation,
    seed_variation_of,
    seed_variation_problems,
    with_seed_variation,
)
from src.image_backends.comfy_warm_reuse import JobTimings
from src.image_backends.comfy_zimage_graphs import (
    ZImageComfyGraph,
    build_zimage_graph,
    canonical_sha256,
    check_zimage_comfy_installation,
    graph_for_zimage_comfy_profile,
    probe_zimage_comfy_graph,
)
from src.image_backends.comfy_zimage_profile import (
    ZImageComfyPlan,
    ZImageComfyProfile,
    ZImageComfyProfileError,
    frozen_zimage_comfy_profile,
    resolve_zimage_comfy_plan,
    validate_zimage_comfy_config,
    zimage_comfy_loras,
    zimage_comfy_profile_for_model,
    zimage_comfy_stage_words,
)
from src.image_backends.comfy_zimage_rework_graphs import (
    build_zimage_rework_graph,
    zimage_rework_graph,
)
from src.image_backends.forge_zimage_profile import zimage_img2img_problems, zimage_stage_is_masked
from src.image_backends.image_backend_types import ImageExecutionRequest, ImageExecutionResult
from src.utils.reused_model import MODEL_CHOICE_KEY, model_choice_of
from src.video.comfy_healthcheck import read_system_stats


def zimage_comfy_strength(profile: ZImageComfyProfile, settings: Mapping[str, Any]) -> float:
    """The strength of an image-to-image stage; refuses, by Forge's own rule, what the stage cannot run."""

    problems = zimage_img2img_problems(settings)
    if settings.get("denoising_strength") is None:
        problems.append("it states no strength (denoise)")
    if zimage_stage_is_masked(settings):
        problems.append("masked edits and outpainting need Forge")
    if problems:
        raise ZImageComfyProfileError(
            f"{profile.display_name} cannot run this img2img stage: " + "; ".join(problems)
        )
    return float(settings["denoising_strength"])


def zimage_comfy_picture(
    profile: ZImageComfyProfile, path: Any, settings: Mapping[str, Any], width: Any, height: Any
) -> InputPicture:
    """The picture an image-to-image stage starts from. It must have the size the stage asks for, when it asks."""

    size = (settings.get("width") or width, settings.get("height") or height)
    picture = inspect_input_picture(path, size if all(size) else None)
    resolve_zimage_comfy_plan(profile, width=picture.width, height=picture.height, seed=0)
    return picture


def _graph_reference(graph: ZImageComfyGraph, pose: Any) -> dict[str, str]:
    reference = graph.reference()
    if pose is None:
        return reference
    return {**reference, "id": reference["id"] + comfy_zimage_pose.GRAPH_SUFFIX}


class ZImageComfyLegMixin:
    """Methods of the Z-Image leg; they use the backend's runtime, history and publish helpers."""

    @staticmethod
    def _require_zimage_comfy_profile(backend_options: Any, model_name: Any) -> ZImageComfyProfile:
        frozen = frozen_zimage_comfy_profile(backend_options)
        selected = zimage_comfy_profile_for_model(str(model_name or ""))
        if selected is None or (frozen is not None and frozen.profile_id != selected.profile_id):
            raise ZImageComfyProfileError(
                "Z-Image Turbo (Comfy) requires its exact model selection; StableNew never switches or falls back "
                "between models"
            )
        return frozen or selected

    def _validate_zimage_comfy_request(
        self, request: ImageExecutionRequest
    ) -> tuple[ZImageComfyProfile, ZImageComfyPlan, InputPicture | None]:
        profile = self._require_zimage_comfy_profile(
            request.backend_options, request.selected_model
        )
        is_img2img = request.stage_name == IMG2IMG and IMG2IMG in profile.modes
        if request.stage_name != "txt2img" and not is_img2img:
            raise ZImageComfyProfileError(
                f"{profile.display_name} {zimage_comfy_stage_words(profile)}"
            )
        if (request.input_image_path is not None) != is_img2img:
            raise ZImageComfyProfileError(
                f"{profile.display_name} takes no input image for txt2img, and needs one for img2img"
            )
        config = stage_settings(request.stage_config) if is_img2img else request.stage_config
        validate_zimage_comfy_config(
            profile,
            config,
            negative=request.negative_prompt,
            model_name=request.selected_model,
            stages=request.stage_chain or (),
        )
        picture = None
        width, height = request.width, request.height
        if is_img2img:
            zimage_comfy_strength(profile, config)
            picture = zimage_comfy_picture(profile, request.input_image_path, config, width, height)
            width, height = picture.width, picture.height
        plan = resolve_zimage_comfy_plan(
            profile,
            width=width,
            height=height,
            seed=request.seed,
            images=request.image_count,
            rng=getattr(self, "_rng", None),
        )
        return profile, plan, picture

    def _zimage_comfy_lora_files(
        self, profile: ZImageComfyProfile, prompt: str
    ) -> list[dict[str, Any]]:
        return self._zimage_comfy_tag_files(profile, zimage_comfy_loras(profile, prompt))

    def _zimage_comfy_tag_files(
        self, profile: ZImageComfyProfile, tags: Iterable[Any]
    ) -> list[dict[str, Any]]:
        """The LoRA files where ComfyUI finds them, each checked against the profile's pinned hash."""

        pins = {pin.logical_name: pin for pin in profile.loras}
        problems: list[str] = []
        files: list[dict[str, Any]] = []
        for tag in tags:
            try:
                assets = self._sdxl_assets or SdxlAssetResolver()  # type: ignore[attr-defined]
                found = assets.resolve("lora", tag.name).evidence()
            except SdxlAssetError as exc:
                problems.append(str(exc).replace(", or switch the Image backend to Forge", ""))
                continue
            if found.get("sha256") != pins[tag.name].sha256:
                problems.append(f"LoRA '{tag.name}' is not the pinned file (its hash differs)")
            files.append({**found, "weight": tag.weight})
        if problems:
            raise ZImageComfyProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )
        return files

    @staticmethod
    def _zimage_comfy_listed(
        info: Any, files: Iterable[Mapping[str, Any]]
    ) -> tuple[list[str], list[str]]:
        """Each LoRA file as the running ComfyUI spells it, and a problem for each one it does not list."""

        names: list[str] = []
        problems: list[str] = []
        for file in files:
            spelling = (
                listed_option(info, "LoraLoaderModelOnly", "lora_name", file["comfy_name"])
                if isinstance(info, Mapping)
                else None
            )
            if spelling is None:
                problems.append(f"ComfyUI does not list the LoRA '{file['comfy_name']}'")
            else:
                names.append(spelling)
        return names, problems

    def _upload_pose_map(self, client: Any, prepared: comfy_zimage_pose.PreparedPoseMap) -> str:
        with tempfile.TemporaryDirectory(dir=self._temp_root) as folder:  # type: ignore[attr-defined]
            path = Path(folder) / prepared.upload_name
            path.write_bytes(prepared.data)
            stored = (
                client.upload_image(path, expected_sha256=sha256(prepared.data).hexdigest()) or {}
            )
        name = str(stored.get("name") or "").strip()
        if not name:
            raise ZImageComfyProfileError("ComfyUI did not accept the pose map")
        subfolder = str(stored.get("subfolder") or "").strip().strip("/\\")
        return f"{subfolder}/{name}" if subfolder else name

    def _execute_zimage_comfy(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> ImageExecutionResult | None:
        face_pass = request.stage_name == ADETAILER
        leg = self._execute_face_pass if face_pass else self._execute_zimage_picture  # type: ignore[attr-defined]
        try:
            return leg(pipeline, request)
        except BaseException:
            # As for SDXL and Klein: a failed stage never leaves the ComfyUI of the stage before it running.
            self._job_hold = getattr(self, "_job_hold", False) or face_pass
            self.end_job()  # type: ignore[attr-defined]
            raise

    def _execute_zimage_picture(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> ImageExecutionResult | None:
        from src.image_backends.comfy_image_backend import (
            ComfyImageUnavailable,
            _cancelled,
            _name_memory_warning,
            _raise_cancelled,
        )

        profile, plan, picture = self._validate_zimage_comfy_request(request)
        # As on Forge, a picture-to-picture stage has no variation seed.
        variation = {} if picture else seed_variation_of(request, getattr(self, "_rng", None))
        loras = self._zimage_comfy_lora_files(profile, str(request.prompt or ""))
        # The pose guide is a text-to-image thing; a later stage of the same job works on its picture.
        pose = (
            comfy_zimage_pose.frozen_pose_unit(request.execution_config)
            if picture is None
            else None
        )
        graph = (
            graph_for_zimage_comfy_profile(profile, len(loras))
            if picture is None
            else zimage_rework_graph(profile, masked=False, loras=len(loras))
        )
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} started")
        timings = JobTimings()
        with timings.part("installation"):
            installation = (
                self._installation(profile)  # type: ignore[attr-defined]
                if self._installation is not None  # type: ignore[attr-defined]
                else check_zimage_comfy_installation(profile, verify_sha256=True)
            )
        if not installation.ready:
            raise ComfyImageUnavailable(
                f"{profile.display_name} is not installed: {installation.summary}"
            )
        if pose is not None and self._installation is None:  # type: ignore[attr-defined]
            with timings.part("installation"):
                comfy_zimage_pose.require_pose_file()
        warm_key = (self.backend_id, profile.profile_id)  # type: ignore[attr-defined]
        with timings.part("lease"):
            claim, transition = self._claim_and_prepare(warm_key)  # type: ignore[attr-defined]
        evidence: dict[str, Any] = {
            "installation": {
                "paths": dict(installation.paths),
                "sha256_verified": installation.sha256_verified,
            },
            "lease": transition.to_dict(),
            **({"loras": loras} if loras else {}),
            **variation,
        }
        if pose is not None:
            evidence["pose"] = {
                **pose.evidence(),
                "model": comfy_zimage_pose.POSE_MODEL.filename,
                "model_sha256": comfy_zimage_pose.POSE_MODEL.sha256,
                "strength": pose.weight,
                "resize_mode": pose.resize_mode,
            }
        if picture is not None:
            strength = zimage_comfy_strength(profile, stage_settings(request.stage_config))
            evidence["img2img"] = {
                "input_image": picture.evidence(),
                "denoising_strength": strength,
                "start_step": img2img_start_step(profile.steps, strength),
            }
        try:
            result = self._execute_zimage_comfy_on_runtime(
                pipeline,
                request,
                profile,
                graph,
                plan,
                evidence,
                timings,
                picture=picture,
                pose=pose,
                warm_runtime=claim.warm,
            )
        except BaseException as exc:
            _name_memory_warning(exc, evidence, request)
            self._release_owned_runtime()  # type: ignore[attr-defined]
            raise
        return self._hold_after_success(result, claim, warm_key)  # type: ignore[attr-defined,no-any-return]

    def _execute_zimage_comfy_on_runtime(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        profile: ZImageComfyProfile,
        graph: ZImageComfyGraph,
        plan: ZImageComfyPlan,
        evidence: dict[str, Any],
        timings: JobTimings,
        *,
        picture: InputPicture | None = None,
        pose: FrozenOpenPose | None = None,
        warm_runtime: bool = False,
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
        problems = list(probe_zimage_comfy_graph(profile, graph, info))
        problems += seed_variation_problems(evidence, info, self._process_manager)  # type: ignore[attr-defined]
        files = evidence.get("loras", ())
        names, missing = self._zimage_comfy_listed(info, files)
        problems += missing
        if pose is not None:
            problems += comfy_zimage_pose.pose_probe(info)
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
        name_part = _safe_component(request.image_name, "txt2img")
        slots: dict[str, Any] = {
            "prompt": strip_lora_tags(request.prompt).strip(),
            "seed": plan.seed,
            "filename_prefix": f"stablenew/{job_part}/{name_part}",
            "loras": tuple(
                (name, float(file["weight"])) for name, file in zip(names, files, strict=True)
            ),
        }
        if picture is None:
            prompt_graph = build_zimage_graph(
                profile, width=plan.width, height=plan.height, **slots
            )
        else:
            with timings.part("upload"):
                stored = upload_input_picture(client, picture, self._temp_root)  # type: ignore[attr-defined]
            prompt_graph = build_zimage_rework_graph(
                profile, start_step=evidence["img2img"]["start_step"], picture=stored, **slots
            )
        if pose is not None:
            with timings.part("upload"):
                prepared = comfy_zimage_pose.prepare_pose_map(pose, plan.width, plan.height)
                stored_map = self._upload_pose_map(client, prepared)
            prompt_graph = comfy_zimage_pose.with_pose(
                prompt_graph,
                picture=stored_map,
                model_name=comfy_zimage_pose.POSE_MODEL.filename,
                strength=pose.weight,
            )
        prompt_graph = with_seed_variation(prompt_graph, evidence)
        with timings.part("generate"):
            returned_id, prompt_id, entry = self._queue_and_wait(  # type: ignore[attr-defined]
                pipeline,
                request,
                client,
                profile,
                prompt_graph,
                _graph_reference(graph, pose),
                job_part,
            )
        job_dir = Path(tempfile.mkdtemp(prefix="stablenew-comfy-image-", dir=self._temp_root))  # type: ignore[attr-defined]
        try:
            with timings.part("download"):
                source = self._fetch_output(client, entry, job_dir)  # type: ignore[attr-defined]
            with timings.part("publish"):
                result = self._publish_zimage_comfy(
                    request,
                    profile,
                    graph,
                    plan,
                    source,
                    {
                        **evidence,
                        "prompt_id": returned_id,
                        "requested_prompt_id": prompt_id,
                        "submitted_graph_sha256": canonical_sha256(prompt_graph),
                        "timings_ms": dict(timings.ms),  # all but the publish that writes this
                    },
                )
            result.backend_metadata["timings_ms"] = dict(timings.ms)
            result.diagnostic_payload["timings_ms"] = dict(timings.ms)
            return result
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _publish_zimage_comfy(
        self,
        request: ImageExecutionRequest,
        profile: ZImageComfyProfile,
        graph: ZImageComfyGraph,
        plan: ZImageComfyPlan,
        source: Path,
        evidence: dict[str, Any],
    ) -> ImageExecutionResult:
        target, manifest_path, run_dir, base_name = self._prepare_target(  # type: ignore[attr-defined]
            request, source, (plan.width, plan.height)
        )
        recipe = {
            "steps": profile.steps,
            "cfg_scale": profile.cfg_scale,
            "width": plan.width,
            "height": plan.height,
        }
        if "img2img" in evidence:
            recipe["denoising_strength"] = evidence["img2img"]["denoising_strength"]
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
            "final_prompt": strip_lora_tags(request.prompt)
            if evidence.get("loras")
            else request.prompt,
            "original_negative_prompt": "",
            "final_negative_prompt": "",
            "path": str(target),
            "output_path": str(target),
            "seed": plan.seed,
            "actual_seed": plan.seed,
            "requested_seed": plan.requested_seed if plan.requested_seed is not None else -1,
            "all_seeds": [plan.seed],
            "comfy_zimage": {
                "graph": _graph_reference(graph, evidence.get("pose")),
                "qualification_status": profile.qualification_status,
                "shift": profile.shift,
                **recipe,
                **evidence,
            },
            "config": {
                "model": profile.model_name,
                **recipe,
                "distilled_cfg_scale": profile.shift,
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
        record_seed_variation(metadata, evidence)
        return self._finish_publish(  # type: ignore[attr-defined,no-any-return]
            request,
            source,
            target,
            manifest_path,
            run_dir,
            base_name,
            metadata,
            {
                "backend_id": self.backend_id,  # type: ignore[attr-defined]
                "executor": "comfy_image_backend",
                "model_profile": profile.reference(),
                "graph": _graph_reference(graph, evidence.get("pose")),
                "prompt_id": evidence.get("prompt_id"),
            },
        )


__all__ = ["ZImageComfyLegMixin", "zimage_comfy_picture", "zimage_comfy_strength"]
