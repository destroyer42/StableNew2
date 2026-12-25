"""KLEIN-COMFY-1: the FLUX.2 Klein 4B text-to-image leg of the Comfy image backend (a mixin of ``ComfyImageBackend``).

Fixed, fail-closed sequence, the same lease, runtime, dispatch and release as the Ideogram 4.6 and Qwen-Image paths:
validate, check the files, lease the runtime, probe the nodes, one ComfyUI request for the picture. Nothing here loads a
model; the runtime does. The request/wait step is the Ideogram leg's ``_queue_and_wait`` (it only reads the profile's
display name), so the two legs cannot drift apart on dispatch or cancellation.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from src.image_backends import comfy_warm_reuse
from src.image_backends.comfy_image_readiness import evaluate_floors, listed_option
from src.image_backends.comfy_klein_edit import (
    KleinReference,
    edit_mode,
    klein_edit_references,
    verify_reference_files,
)
from src.image_backends.comfy_klein_face_pass import validate_klein_face_pass_njr
from src.image_backends.comfy_klein_graphs import (
    KleinComfyGraph,
    build_edit_graph,
    build_t2i_graph,
    canonical_sha256,
    check_klein_comfy_installation,
    edit_graph_for,
    graph_for_klein_comfy_profile,
    probe_klein_comfy_graph,
)
from src.image_backends.comfy_klein_lora import (
    klein_comfy_lora_selection,
    klein_lora_shape_problem,
    selection_from_config,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_EDIT_STAGES,
    KleinComfyPlan,
    KleinComfyProfile,
    KleinComfyProfileError,
    check_klein_comfy_negative,
    frozen_klein_comfy_profile,
    klein_comfy_profile_for_model,
    resolve_klein_comfy_plan,
    validate_klein_comfy_config,
    validate_klein_comfy_njr,
)
from src.image_backends.comfy_qwen_image_lora import strip_lora_tags
from src.image_backends.comfy_sdxl_assets import SdxlAssetError, SdxlAssetResolver
from src.image_backends.comfy_sdxl_img2img import ADETAILER
from src.image_backends.comfy_seed_variation import (
    record_seed_variation,
    seed_variation_of,
    seed_variation_problems,
    with_seed_variation,
)
from src.image_backends.comfy_warm_reuse import JobTimings
from src.image_backends.image_backend_types import ImageExecutionRequest, ImageExecutionResult
from src.utils.reused_model import MODEL_CHOICE_KEY, model_choice_of
from src.video.comfy_healthcheck import read_system_stats


class KleinComfyLegMixin:
    """Methods of the Klein leg; they use the backend's runtime, history and publish helpers."""

    # -- admission -----------------------------------------------------------------------------------------------

    @staticmethod
    def _require_klein_comfy_profile(backend_options: Any, model_name: Any) -> KleinComfyProfile:
        frozen = frozen_klein_comfy_profile(backend_options)
        selected = klein_comfy_profile_for_model(str(model_name or ""))
        profile = frozen or selected
        if profile is None or (selected is None and frozen is not None):
            raise KleinComfyProfileError(
                "FLUX.2 Klein (Comfy) requires its exact model selection; StableNew never switches or falls back "
                "between models"
            )
        return profile

    def _validate_klein_comfy_njr(self, njr: Any, stage_names: list[str]) -> None:
        profile = self._require_klein_comfy_profile(
            getattr(njr, "backend_options", None), getattr(njr, "base_model", None)
        )
        validate_klein_comfy_njr(njr, list(stage_names))
        prompt = str(getattr(njr, "positive_prompt", "") or "")
        self._klein_comfy_prompt_check(profile, prompt)
        problems = klein_comfy_lora_selection(
            profile,
            prompt,
            declared=[(tag.name, tag.weight) for tag in getattr(njr, "lora_tags", None) or ()],
            resolver=self._lora_resolver,  # type: ignore[attr-defined]
            selection=selection_from_config(getattr(njr, "config", None)),
        )[0]
        if problems:
            raise KleinComfyProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )
        validate_klein_face_pass_njr(profile, njr, self._lora_resolver)  # type: ignore[attr-defined]

    @staticmethod
    def _klein_comfy_prompt_check(profile: KleinComfyProfile, prompt: str) -> None:
        if not prompt.strip():
            raise KleinComfyProfileError(f"{profile.display_name} needs a prompt")
        if not profile.max_loras and "<lora:" in prompt.lower():
            raise KleinComfyProfileError(f"{profile.display_name} takes no LoRA tags in its prompt")

    def _klein_comfy_loras(
        self, profile: KleinComfyProfile, request: ImageExecutionRequest
    ) -> list[dict[str, Any]]:
        """The job's LoRA file, checked afresh: what it says it fits, where ComfyUI finds it, and its layers."""

        problems, decisions, tags = klein_comfy_lora_selection(
            profile,
            str(request.prompt or ""),
            resolver=self._lora_resolver,  # type: ignore[attr-defined]
            selection=selection_from_config(request.execution_config),
        )
        if problems:
            raise KleinComfyProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )
        return self._klein_comfy_lora_files(profile, tags, decisions)

    def _klein_comfy_lora_files(
        self, profile: KleinComfyProfile, tags: Sequence[Any], decisions: Sequence[Any]
    ) -> list[dict[str, Any]]:
        """Where ComfyUI finds each LoRA that passed the fit check; refuses a missing file or wrong layers."""

        problems: list[str] = []
        files: list[dict[str, Any]] = []
        for tag, decision in zip(tags, decisions, strict=True):
            try:
                assets = self._sdxl_assets or SdxlAssetResolver()  # type: ignore[attr-defined]
                file = assets.resolve("lora", tag.name)
            except SdxlAssetError as exc:
                problems.append(str(exc).replace(", or switch the Image backend to Forge", ""))
                continue
            shape = klein_lora_shape_problem(file.path)
            if shape:
                problems.append(f"LoRA '{tag.name}' does not fit this model: {shape}")
            files.append({**file.evidence(), "weight": tag.weight, "fit": decision.as_dict()})
        if problems:
            raise KleinComfyProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )
        return files

    def _validate_klein_comfy_request(
        self, request: ImageExecutionRequest
    ) -> tuple[KleinComfyProfile, KleinComfyGraph, KleinComfyPlan]:
        profile = self._require_klein_comfy_profile(request.backend_options, request.selected_model)
        if profile.max_references and (request.stage_name,) == KLEIN_EDIT_STAGES:
            return self._validate_klein_comfy_edit(profile, request)
        if request.stage_name != "txt2img":
            raise KleinComfyProfileError(f"{profile.display_name} supports only txt2img")
        if request.input_image_path is not None:
            raise KleinComfyProfileError(f"{profile.display_name} takes no input image")
        self._klein_comfy_prompt_check(profile, str(request.prompt or ""))
        validate_klein_comfy_config(
            profile,
            request.stage_config,
            negative=request.negative_prompt,
            model_name=request.selected_model,
        )
        plan = resolve_klein_comfy_plan(
            profile,
            width=request.width,
            height=request.height,
            seed=request.seed,
            images=request.image_count,
            rng=getattr(self, "_rng", None),
        )
        negative = str(request.negative_prompt or "").strip()
        check_klein_comfy_negative(profile, negative, request.prompt)
        return profile, graph_for_klein_comfy_profile(profile, negative=negative), plan

    def _validate_klein_comfy_edit(
        self, profile: KleinComfyProfile, request: ImageExecutionRequest
    ) -> tuple[KleinComfyProfile, KleinComfyGraph, KleinComfyPlan]:
        """The edit's own check: its frozen references, and an output at the edited picture's size."""

        self._klein_comfy_prompt_check(profile, str(request.prompt or ""))
        references = self._klein_comfy_references(profile, request)
        first = references[0]
        if (request.width, request.height) not in ((None, None), (first.width, first.height)):
            raise KleinComfyProfileError(
                f"{profile.display_name} makes an edit at the edited picture's own size "
                f"({first.width}x{first.height}), not {request.width}x{request.height}"
            )
        plan = resolve_klein_comfy_plan(
            profile,
            width=first.width,
            height=first.height,
            seed=request.seed,
            images=request.image_count,
            rng=getattr(self, "_rng", None),
        )
        return profile, edit_graph_for(profile, len(references)), plan

    @staticmethod
    def _klein_comfy_references(
        profile: KleinComfyProfile, request: ImageExecutionRequest
    ) -> tuple[KleinReference, ...]:
        """The references of an edit request in order; empty for text-to-image."""

        if (request.stage_name,) != KLEIN_EDIT_STAGES:
            return ()
        return klein_edit_references(
            profile,
            request.stage_config,
            input_paths=[request.input_image_path] if request.input_image_path else [],
            prompt=str(request.prompt or ""),
            negative=str(request.negative_prompt or ""),
        )

    def _upload_klein_references(
        self, client: Any, references: tuple[KleinReference, ...]
    ) -> tuple[str, ...]:
        """Give ComfyUI each reference under a name made from its content, and return the names it stored them under.

        Two references can have the same file name in different folders, and ComfyUI keeps one file per name.
        """

        from src.image_backends.comfy_image_backend import ComfyImageUnavailable

        names: list[str] = []
        folder = Path(tempfile.mkdtemp(prefix="stablenew-klein-ref-", dir=self._temp_root))  # type: ignore[attr-defined]
        try:
            for reference in references:
                suffix = Path(reference.path).suffix.lower() or ".png"
                copy = folder / f"stablenew_klein_{reference.sha256[:32]}{suffix}"
                shutil.copyfile(reference.path, copy)
                stored = client.upload_image(copy, expected_sha256=reference.sha256)
                name = str((stored or {}).get("name") or "").strip()
                if not name:
                    raise ComfyImageUnavailable(
                        f"ComfyUI did not accept the reference picture {reference.name}"
                    )
                subfolder = str(stored.get("subfolder") or "").strip().strip("/\\")
                names.append(f"{subfolder}/{name}" if subfolder else name)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return tuple(names)

    # -- execution -----------------------------------------------------------------------------------------------

    def _execute_klein_comfy(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> ImageExecutionResult | None:
        face_pass = request.stage_name == ADETAILER
        leg = self._execute_face_pass if face_pass else self._execute_klein_picture  # type: ignore[attr-defined]
        try:
            return leg(pipeline, request)
        except BaseException:
            # As for SDXL: a failed stage never leaves the ComfyUI of the stage before it running.
            self._job_hold = getattr(self, "_job_hold", False) or face_pass
            self.end_job()  # type: ignore[attr-defined]
            raise

    def _execute_klein_picture(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> ImageExecutionResult | None:
        from src.image_backends.comfy_image_backend import (
            ComfyImageUnavailable,
            _cancelled,
            _name_memory_warning,
            _raise_cancelled,
        )

        profile, graph, plan = self._validate_klein_comfy_request(request)
        references = self._klein_comfy_references(profile, request)
        verify_reference_files(references)
        loras = [] if references else self._klein_comfy_loras(profile, request)
        # An edit has no variation rows: it starts from the picture's own size and seed.
        variation = {} if references else seed_variation_of(request, getattr(self, "_rng", None))
        if loras:
            graph = graph_for_klein_comfy_profile(
                profile, negative=str(request.negative_prompt or ""), lora=True
            )
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} started")
        timings = JobTimings()
        with timings.part("installation"):
            installation = (
                self._installation(profile)  # type: ignore[attr-defined]
                if self._installation is not None  # type: ignore[attr-defined]
                else check_klein_comfy_installation(profile, verify_sha256=True)
            )
        if not installation.ready:
            raise ComfyImageUnavailable(
                f"{profile.display_name} is not installed: {installation.summary}"
            )
        # The same keep-warm as SDXL. Both profile versions load the same three files, so they share one key.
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
            **(
                {
                    "mode": edit_mode(references),
                    "references": [
                        {"position": position, "name": item.name, **item.to_dict()}
                        for position, item in enumerate(references, 1)
                    ],
                }
                if references
                else {}
            ),
        }
        try:
            result = self._execute_klein_comfy_on_runtime(
                pipeline, request, profile, graph, plan, evidence, timings, warm_runtime=claim.warm
            )
        except BaseException as exc:
            _name_memory_warning(exc, evidence, request)
            self._release_owned_runtime()  # type: ignore[attr-defined]
            raise
        return self._hold_after_success(result, claim, warm_key, request)  # type: ignore[attr-defined,no-any-return]

    def _execute_klein_comfy_on_runtime(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        profile: KleinComfyProfile,
        graph: KleinComfyGraph,
        plan: KleinComfyPlan,
        evidence: dict[str, Any],
        timings: JobTimings,
        *,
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
        problems = list(probe_klein_comfy_graph(profile, graph, info))
        problems += seed_variation_problems(evidence, info, self._process_manager)  # type: ignore[attr-defined]
        loras: list[tuple[str, float]] = []
        for item in evidence.get("loras", ()):
            spelling = listed_option(info, "LoraLoaderModelOnly", "lora_name", item["comfy_name"])
            if spelling is None:
                problems.append(f"ComfyUI does not list the LoRA '{item['comfy_name']}'")
            else:
                loras.append((spelling, float(item["weight"])))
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
        prefix = f"stablenew/{job_part}/{name_part}"
        references = self._klein_comfy_references(profile, request)
        if references:
            with timings.part("upload"):
                images = self._upload_klein_references(client, references)
            for item, image in zip(evidence["references"], images, strict=True):
                item["comfy_name"] = image
            prompt_graph = build_edit_graph(
                profile,
                prompt=str(request.prompt).strip(),
                width=plan.width,
                height=plan.height,
                seed=plan.seed,
                filename_prefix=prefix,
                images=images,
            )
        else:
            prompt_graph = build_t2i_graph(
                profile,
                prompt=strip_lora_tags(request.prompt).strip()
                if loras
                else str(request.prompt).strip(),
                width=plan.width,
                height=plan.height,
                seed=plan.seed,
                filename_prefix=prefix,
                negative=str(request.negative_prompt or "").strip(),
                loras=tuple(loras),
            )
        prompt_graph = with_seed_variation(prompt_graph, evidence)
        with timings.part("generate"):
            returned_id, prompt_id, entry = self._queue_and_wait(  # type: ignore[attr-defined]
                pipeline, request, client, profile, prompt_graph, graph.reference(), job_part
            )
        job_dir = Path(tempfile.mkdtemp(prefix="stablenew-comfy-image-", dir=self._temp_root))  # type: ignore[attr-defined]
        try:
            with timings.part("download"):
                source = self._fetch_output(client, entry, job_dir)  # type: ignore[attr-defined]
            with timings.part("publish"):
                result = self._publish_klein_comfy(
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

    def _publish_klein_comfy(
        self,
        request: ImageExecutionRequest,
        profile: KleinComfyProfile,
        graph: KleinComfyGraph,
        plan: KleinComfyPlan,
        source: Path,
        evidence: dict[str, Any],
    ) -> ImageExecutionResult:
        target, manifest_path, run_dir, base_name = self._prepare_target(  # type: ignore[attr-defined]
            request, source, (plan.width, plan.height)
        )
        negative = str(request.negative_prompt or "").strip()
        nag = profile.nag.to_dict() if profile.nag is not None and negative else None
        # Which global words the compile added (only new jobs record any); the same names SDXL's manifest uses.
        provenance = request.context_metadata.get("provenance")
        global_words = (provenance or {}).get("global_negative")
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
            "original_negative_prompt": str(request.negative_prompt or ""),
            "final_negative_prompt": negative,
            **(
                {
                    "global_negative_applied": True,
                    "global_negative_terms": str(global_words["terms"]),
                }
                if global_words
                else {}
            ),
            **(
                {"input_image": str(request.input_image_path)} if evidence.get("references") else {}
            ),
            "path": str(target),
            "output_path": str(target),
            "seed": plan.seed,
            "actual_seed": plan.seed,
            "requested_seed": plan.requested_seed if plan.requested_seed is not None else -1,
            "all_seeds": [plan.seed],
            "comfy_klein": {
                "graph": graph.reference(),
                "qualification_status": profile.qualification_status,
                "steps": profile.steps,
                "cfg_scale": profile.cfg_scale,
                "width": plan.width,
                "height": plan.height,
                **({"nag": nag} if nag else {}),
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
                "graph": graph.reference(),
                **({"nag": nag} if nag else {}),
                "prompt_id": evidence.get("prompt_id"),
            },
        )
