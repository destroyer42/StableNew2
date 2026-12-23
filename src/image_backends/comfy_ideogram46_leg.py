"""IMG-IDEOGRAM46: the Ideogram 4.6 leg (text-to-image, and the edit of one picture) of the Comfy image backend (a mixin of ``ComfyImageBackend``).

Fixed, fail-closed sequence, the same lease, runtime, dispatch and release as the Qwen-Image path: validate, check the
files, lease the runtime, probe the nodes, then one ComfyUI request for the caption (the 4.6 prompt writer, skipped for a
caption the user wrote as JSON) and one for the picture. Nothing here loads a model; the runtime does.
"""

from __future__ import annotations

import shutil
import tempfile
import uuid
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from src.image_backends.comfy_ideogram46_edit import (
    edit_output_size,
    ideogram46_edit_source,
    verify_edit_source,
)
from src.image_backends.comfy_ideogram46_graphs import (
    IDEOGRAM46_EDIT_MAGIC,
    IDEOGRAM46_MAGIC,
    SNAPBACK_NODE_CLASS,
    Ideogram46Graph,
    build_edit_graph,
    build_magic_graph,
    build_t2i_graph,
    canonical_sha256,
    caption_from_history,
    check_ideogram46_installation,
    graph_for_ideogram46_profile,
    listed_loras,
    probe_ideogram46_graph,
)
from src.image_backends.comfy_ideogram46_lora import (
    ideogram46_lora_files,
    ideogram46_lora_selection,
)
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_EDIT_STAGES,
    Ideogram46Plan,
    Ideogram46Profile,
    Ideogram46ProfileError,
    frozen_ideogram46_profile,
    ideogram46_profile_for_model,
    resolve_ideogram46_plan,
    validate_ideogram46_config,
    validate_ideogram46_njr,
)
from src.image_backends.comfy_image_readiness import evaluate_floors
from src.image_backends.comfy_klein_edit import KleinReference
from src.image_backends.forge_klein_profile import MODE_SINGLE_REFERENCE_EDIT
from src.image_backends.ideogram4_caption import (
    CaptionError,
    is_authored_caption,
    resolve_caption,
)
from src.image_backends.ideogram4_lora import strip_lora_tags
from src.image_backends.image_backend_types import ImageExecutionRequest, ImageExecutionResult
from src.services.runtime_transition_service import RuntimeTransitionError
from src.video.comfy_healthcheck import read_system_stats

MODE_MAGIC_PROMPT = "magic_prompt"


class Ideogram46LegMixin:
    """Methods of the 4.6 leg; they use the backend's runtime, history and publish helpers."""

    # -- admission -----------------------------------------------------------------------------------------------

    @staticmethod
    def _require_ideogram46_profile(backend_options: Any, model_name: Any) -> Ideogram46Profile:
        frozen = frozen_ideogram46_profile(backend_options)
        selected = ideogram46_profile_for_model(str(model_name or ""))
        profile = frozen or selected
        if profile is None or (selected is None and frozen is not None):
            raise Ideogram46ProfileError(
                "Ideogram 4.6 (Comfy) requires its exact model selection; StableNew never switches or falls back "
                "between models"
            )
        return profile

    def _validate_ideogram46_njr(self, njr: Any, stage_names: list[str]) -> None:
        profile = self._require_ideogram46_profile(
            getattr(njr, "backend_options", None), getattr(njr, "base_model", None)
        )
        validate_ideogram46_njr(njr, list(stage_names))
        if profile.edits:
            return  # the edit's own check covers its instruction, and it takes no LoRA
        prompt = str(getattr(njr, "positive_prompt", "") or "")
        self._ideogram46_caption_check(profile, prompt)
        problems = ideogram46_lora_selection(
            profile,
            prompt,
            self._lora_resolver,  # type: ignore[attr-defined]
            [(tag.name, tag.weight) for tag in getattr(njr, "lora_tags", None) or ()],
        )[0]
        if problems:
            raise Ideogram46ProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )

    @staticmethod
    def _ideogram46_text(profile: Ideogram46Profile, prompt: Any) -> str:
        """The words the caption is made from: without LoRA tags where the version takes LoRAs."""

        text = str(prompt or "")
        return strip_lora_tags(text) if profile.max_loras else text

    @classmethod
    def _ideogram46_caption_check(cls, profile: Ideogram46Profile, prompt: str) -> None:
        prompt = cls._ideogram46_text(profile, prompt)
        if not prompt.strip():
            raise Ideogram46ProfileError(f"{profile.display_name} needs a prompt")
        if is_authored_caption(prompt):
            try:
                resolve_caption(prompt)
            except CaptionError as exc:
                raise Ideogram46ProfileError(
                    f"{profile.display_name} cannot run this prompt: {exc}"
                ) from exc

    def _validate_ideogram46_request(
        self, request: ImageExecutionRequest
    ) -> tuple[Ideogram46Profile, Ideogram46Graph, Ideogram46Plan]:
        profile = self._require_ideogram46_profile(request.backend_options, request.selected_model)
        if profile.edits:
            return self._validate_ideogram46_edit(profile, request)
        if request.stage_name != "txt2img":
            raise Ideogram46ProfileError(f"{profile.display_name} supports only txt2img")
        if request.input_image_path is not None:
            raise Ideogram46ProfileError(f"{profile.display_name} takes no input image")
        self._ideogram46_caption_check(profile, str(request.prompt or ""))
        validate_ideogram46_config(
            profile,
            request.stage_config,
            negative=request.negative_prompt,
            model_name=request.selected_model,
        )
        plan = resolve_ideogram46_plan(
            profile,
            width=request.width,
            height=request.height,
            seed=request.seed,
            images=request.image_count,
            rng=getattr(self, "_rng", None),
        )
        return profile, graph_for_ideogram46_profile(profile), plan

    def _validate_ideogram46_edit(
        self, profile: Ideogram46Profile, request: ImageExecutionRequest
    ) -> tuple[Ideogram46Profile, Ideogram46Graph, Ideogram46Plan]:
        source = self._ideogram46_source(profile, request)
        assert source is not None
        if (request.width, request.height) not in ((None, None), (source.width, source.height)):
            raise Ideogram46ProfileError(
                f"{profile.display_name} makes an edit at the picture's own size "
                f"({source.width}x{source.height}), not {request.width}x{request.height}"
            )
        seeded = resolve_ideogram46_plan(  # the seed and image-count rules; the size is the picture's own
            profile,
            width=None,
            height=None,
            seed=request.seed,
            images=request.image_count,
            rng=getattr(self, "_rng", None),
        )
        plan = replace(seeded, width=source.width, height=source.height)
        return profile, graph_for_ideogram46_profile(profile), plan

    @staticmethod
    def _ideogram46_source(
        profile: Ideogram46Profile, request: ImageExecutionRequest
    ) -> KleinReference | None:
        """The frozen picture of an edit request; ``None`` for text-to-image."""

        if not profile.edits:
            return None
        if (request.stage_name,) != IDEOGRAM46_EDIT_STAGES:
            raise Ideogram46ProfileError(
                f"{profile.display_name} v{profile.version} only edits one existing picture"
            )
        return ideogram46_edit_source(
            profile,
            request.stage_config,
            input_paths=[request.input_image_path] if request.input_image_path else [],
            prompt=str(request.prompt or ""),
            negative=str(request.negative_prompt or ""),
        )

    # -- execution -----------------------------------------------------------------------------------------------

    def _execute_ideogram46(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> ImageExecutionResult | None:
        from src.image_backends.comfy_image_backend import (
            ComfyImageUnavailable,
            _cancelled,
            _name_memory_warning,
            _raise_cancelled,
        )

        profile, graph, plan = self._validate_ideogram46_request(request)
        source = self._ideogram46_source(profile, request)
        if source is not None:
            verify_edit_source(source)
        text = self._ideogram46_text(profile, request.prompt)
        needs_magic = not is_authored_caption(text)
        problems, loras = ideogram46_lora_files(
            profile,
            str(request.prompt),
            resolver=self._lora_resolver,  # type: ignore[attr-defined]
            assets=self._sdxl_assets,  # type: ignore[attr-defined]
        )
        if problems:
            raise Ideogram46ProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} started")
        installation = (
            self._installation(profile)  # type: ignore[attr-defined]
            if self._installation is not None  # type: ignore[attr-defined]
            else check_ideogram46_installation(
                profile, include_caption=needs_magic, verify_sha256=True
            )
        )
        if not installation.ready:
            raise ComfyImageUnavailable(
                f"{profile.display_name} is not installed: {installation.summary}"
            )
        transition = self._transition.prepare_for(self.transition_target)  # type: ignore[attr-defined]
        if not transition.ready:
            raise RuntimeTransitionError(transition)
        evidence: dict[str, Any] = {
            "installation": {
                "paths": dict(installation.paths),
                "sha256_verified": installation.sha256_verified,
            },
            "lease": transition.to_dict(),
            **({"loras": loras} if loras else {}),
            **(
                {
                    "mode": MODE_SINGLE_REFERENCE_EDIT,
                    "source": {"name": source.name, **source.to_dict()},
                }
                if source is not None
                else {}
            ),
        }
        try:
            result = self._execute_ideogram46_on_runtime(
                pipeline, request, profile, graph, plan, evidence, needs_magic=needs_magic
            )
        except BaseException as exc:
            _name_memory_warning(exc, evidence, request)
            self._release_owned_runtime()  # type: ignore[attr-defined]
            raise
        release = self._release_owned_runtime()  # type: ignore[attr-defined]
        result.backend_metadata["runtime_release"] = dict(release)
        result.diagnostic_payload["runtime_release"] = dict(release)
        return result

    def _queue_and_wait(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        client: Any,
        profile: Ideogram46Profile,
        prompt_graph: dict[str, Any],
        graph_reference: dict[str, str],
        job_part: str,
    ) -> tuple[str, str, dict[str, Any]]:
        from src.image_backends.comfy_image_backend import (
            ComfyImageExecutionError,
            _cancelled,
            _raise_cancelled,
        )

        prompt_id = str(uuid.uuid4())
        payload = {
            "prompt": prompt_graph,
            "prompt_id": prompt_id,
            "client_id": f"stablenew-{job_part}",
            "extra_data": {"backend_id": self.backend_id, **graph_reference},  # type: ignore[attr-defined]
        }
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} was queued")
        # Not retried: a DispatchOutcomeUnknown here means ComfyUI may already be running this prompt.
        response = client.queue_prompt(payload)
        returned_id = str((response or {}).get("prompt_id") or "").strip()
        if not returned_id:
            raise ComfyImageExecutionError(
                "no_prompt_id", "ComfyUI accepted the graph but returned no prompt id"
            )
        entry = self._wait_for_history(pipeline, request, client, returned_id, profile)  # type: ignore[attr-defined]
        return returned_id, prompt_id, entry

    def _execute_ideogram46_on_runtime(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        profile: Ideogram46Profile,
        graph: Ideogram46Graph,
        plan: Ideogram46Plan,
        evidence: dict[str, Any],
        *,
        needs_magic: bool,
    ) -> ImageExecutionResult:
        from src.image_backends.comfy_image_backend import (
            ComfyImageUnavailable,
            _safe_component,
        )
        from src.video.comfy_workflow_backend import _actual_runtime_identity

        base_url = self._ensure_owned_runtime(profile.display_name)  # type: ignore[attr-defined]
        client = self._client(base_url)  # type: ignore[attr-defined]
        info = client.get_object_info()
        problems = list(probe_ideogram46_graph(profile, graph, info, magic=needs_magic))
        edit_source = self._ideogram46_source(profile, request)
        snapback = edit_source is not None and SNAPBACK_NODE_CLASS in info
        lora_problems, loras = listed_loras(evidence.get("loras", ()), info)
        problems.extend(lora_problems)
        if problems:
            raise ComfyImageUnavailable(
                f"{profile.display_name} cannot run on this ComfyUI: " + "; ".join(problems)
            )
        system_stats = read_system_stats(
            client,
            self._process_manager,
            cancel_token=request.cancel_token,  # type: ignore[attr-defined]
        )
        evidence["floors"] = evaluate_floors(profile, system_stats)
        self._emit_memory_warning(pipeline, request, evidence["floors"]["warnings"])  # type: ignore[attr-defined]
        evidence["actual_runtime"] = _actual_runtime_identity(system_stats)
        job_part = _safe_component(request.job_id, "job")
        name_part = _safe_component(request.image_name, "txt2img")
        text = self._ideogram46_text(profile, request.prompt)
        image: str | None = None
        writer = IDEOGRAM46_MAGIC
        if edit_source is not None:
            writer = IDEOGRAM46_EDIT_MAGIC
            [image] = self._upload_klein_references(client, (edit_source,))  # type: ignore[attr-defined]
            evidence["source"]["comfy_name"] = image
            evidence["snapback"] = snapback
        if needs_magic:
            magic_graph = build_magic_graph(
                profile,
                prompt=text.strip(),
                width=plan.width,
                height=plan.height,
                seed=plan.seed,
                image=image,
            )
            magic_id, _, magic_entry = self._queue_and_wait(
                pipeline,
                request,
                client,
                profile,
                magic_graph,
                writer.reference(),
                job_part,
            )
            caption = caption_from_history(magic_entry)
            evidence["caption"] = {
                "mode": MODE_MAGIC_PROMPT,
                "prompt_id": magic_id,
                "graph": writer.reference(),
                "submitted_graph_sha256": canonical_sha256(magic_graph),
                "caption_text": caption,
            }
        else:
            resolution = resolve_caption(text)
            caption = resolution.caption_json
            evidence["caption"] = resolution.to_manifest()
        prefix = f"stablenew/{job_part}/{name_part}"
        if edit_source is not None and image is not None:
            prompt_graph = build_edit_graph(
                profile,
                caption=caption,
                image=image,
                seed=plan.seed,
                filename_prefix=prefix,
                snapback=snapback,
            )
            width, height = edit_output_size(edit_source, snapback=snapback)
            plan = replace(plan, width=width, height=height)
        else:
            prompt_graph = build_t2i_graph(
                profile,
                caption=caption,
                width=plan.width,
                height=plan.height,
                seed=plan.seed,
                filename_prefix=prefix,
                loras=loras,
            )
        returned_id, prompt_id, entry = self._queue_and_wait(
            pipeline, request, client, profile, prompt_graph, graph.reference(), job_part
        )
        job_dir = Path(tempfile.mkdtemp(prefix="stablenew-comfy-image-", dir=self._temp_root))  # type: ignore[attr-defined]
        try:
            source = self._fetch_output(client, entry, job_dir)  # type: ignore[attr-defined]
            return self._publish_ideogram46(
                request,
                profile,
                graph,
                plan,
                source,
                caption,
                {
                    **evidence,
                    "prompt_id": returned_id,
                    "requested_prompt_id": prompt_id,
                    "submitted_graph_sha256": canonical_sha256(prompt_graph),
                },
            )
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def _publish_ideogram46(
        self,
        request: ImageExecutionRequest,
        profile: Ideogram46Profile,
        graph: Ideogram46Graph,
        plan: Ideogram46Plan,
        source: Path,
        caption: str,
        evidence: dict[str, Any],
    ) -> ImageExecutionResult:
        target, manifest_path, run_dir, base_name = self._prepare_target(  # type: ignore[attr-defined]
            request, source, (plan.width, plan.height)
        )
        files = {asset.filename: asset.sha256 for asset in profile.assets}
        if evidence.get("caption", {}).get("mode") == MODE_MAGIC_PROMPT:
            files[profile.magic_lora.filename] = profile.magic_lora.sha256
        metadata: dict[str, Any] = {
            "name": target.stem,
            "stage": request.stage_name,
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "job_id": request.job_id,
            "image_backend_id": self.backend_id,  # type: ignore[attr-defined]
            "model": profile.model_name,
            "model_profile": profile.reference(),
            "model_identity": {
                "repo_id": profile.repo_id,
                "revision": profile.revision,
                "files": files,
            },
            "original_prompt": request.prompt,
            "final_prompt": caption,
            "original_negative_prompt": "",
            "final_negative_prompt": "",
            **({"input_image": str(request.input_image_path)} if profile.edits else {}),
            "path": str(target),
            "output_path": str(target),
            "seed": plan.seed,
            "actual_seed": plan.seed,
            "requested_seed": plan.requested_seed if plan.requested_seed is not None else -1,
            "all_seeds": [plan.seed],
            "comfy_ideogram46": {
                "graph": graph.reference(),
                "licence": profile.licence,
                "qualification_status": profile.qualification_status,
                "steps": profile.steps,
                "width": plan.width,
                "height": plan.height,
                **evidence,
            },
            "config": {
                "model": profile.model_name,
                "steps": profile.steps,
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
                "graph": graph.reference(),
                "prompt_id": evidence.get("prompt_id"),
            },
        )
