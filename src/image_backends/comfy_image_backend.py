"""The Comfy still-image backend (PR-IMG-COMFY-100): Qwen-Image 2.1 txt2img on StableNew's managed ComfyUI.

One backend behind the existing ``ImageBackendRegistry`` (PR-IMG-100 COA B); the runner, queue, NJR, history and
cancellation authorities are the existing ones, and Comfy's own queue and history stay private to this adapter.
``execute`` runs a fixed, fail-closed sequence:

1. **validate** the frozen intent again (profile, envelope, plan) - pure;
2. **assets**: every pinned file is installed at its exact size and SHA-256 (nothing is downloaded or moved);
3. **lease** the GPU: ``RuntimeTransitionCoordinator.prepare_for("comfy")`` releases StableNew's own WebUI-family
   runtime and the SVD cache through their owners; an external occupant refuses the job;
4. **runtime**: a StableNew-owned managed ComfyUI launched with the managed flags; an external ComfyUI is refused;
5. **probe** ``object_info`` (node classes, file names, encoder type) and the **floors** from ``system_stats``;
6. **dispatch once**: one frozen graph, one prompt, a caller-chosen prompt id; an ambiguous POST is never replayed;
7. **observe** the prompt's history; cancellation interrupts or dequeues this prompt only;
8. **artifacts**: the one PNG is fetched into the run directory, re-saved with StableNew's embedded metadata and given
   a manifest with full provenance;
9. **release** the owned ComfyUI on every exit path (the graph's runtime policy). The SDXL and Klein paths may instead *hold*
   it warm for a bounded idle grace after a successful job (PR-IMG-COMFY-382, mirroring VID-WARM-373): the next job on the
   same path claims the hold before it prepares the runtime and skips the cold start; any other job, a failure, the grace elapsing or
   application exit ends it. Qwen-Image keeps its qualified release-after-every-job policy.

Nothing is retried (except a status poll that got no answer, until the history deadline) and nothing falls back to
another backend. No ``src/video`` behaviour is changed: the managed
runtime, transport and the pure prompt-observation predicates are reused as they are.
"""

from __future__ import annotations

import logging
import random
import re
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.image_backends import comfy_seed_variation, comfy_warm_reuse
from src.image_backends.comfy_black_picture import ComfyImageExecutionError, refuse_black_picture
from src.image_backends.comfy_face_pass_leg import FacePassLegMixin, sdxl_warm_key
from src.image_backends.comfy_ideogram46_leg import Ideogram46LegMixin
from src.image_backends.comfy_ideogram46_profile import is_ideogram46_selection
from src.image_backends.comfy_image_graphs import (
    SAVE_NODE_ID,
    SDXL_I2I,
    SDXL_I2I_VARIATION,
    SDXL_T2I,
    SDXL_T2I_VARIATION,
    SDXL_VARIATION_FILE,
    SDXL_VARIATION_NODE,
    ComfyImageGraph,
    ComfySdxlGraph,
    SdxlGraphSlots,
    canonical_sha256,
    graph_for_profile,
)
from src.image_backends.comfy_image_readiness import (
    ComfyInstallationStatus,
    check_installation,
    evaluate_floors,
    listed_option,
    probe_object_info,
    probe_sdxl_graph,
)
from src.image_backends.comfy_klein_leg import KleinComfyLegMixin
from src.image_backends.comfy_klein_profile import is_klein_comfy_selection
from src.image_backends.comfy_qwen_edit import frozen_qwen_edit_profile, validate_qwen_edit_njr
from src.image_backends.comfy_qwen_edit_leg import QwenEditLegMixin
from src.image_backends.comfy_qwen_image_lora import (
    lora_shape_problem,
    qwen_lora_selection,
    strip_lora_tags,
)
from src.image_backends.comfy_qwen_image_profile import (
    QwenImagePlan,
    QwenImageProfile,
    QwenImageProfileError,
    frozen_qwen_image_profile,
    qwen_model_matches,
    resolve_qwen_image_plan,
    validate_qwen_image_config,
    validate_qwen_image_njr,
)
from src.image_backends.comfy_sdxl_assets import SdxlAssetError, SdxlAssetResolver
from src.image_backends.comfy_sdxl_embeddings import run_with_embeddings
from src.image_backends.comfy_sdxl_img2img import (
    ADETAILER,
    IMG2IMG,
    InputPicture,
    img2img_negative,
    inspect_input_picture,
    stage_settings,
    upload_input_picture,
)
from src.image_backends.comfy_sdxl_mapping import ComfySdxlMappingError
from src.image_backends.comfy_sdxl_profile import (
    SDXL_RUN_PROFILE,
    SdxlComfyPlan,
    is_sdxl_comfy_selection,
    resolve_sdxl_comfy_plan,
    validate_sdxl_comfy_njr,
)
from src.image_backends.comfy_sdxl_prompts import resolve_sdxl_prompts
from src.image_backends.comfy_warm_reuse import JobTimings
from src.image_backends.comfy_zimage_leg import ZImageComfyLegMixin
from src.image_backends.comfy_zimage_profile import (
    is_zimage_comfy_selection,
    validate_zimage_comfy_njr,
)
from src.image_backends.forge_klein_lora import LoraResolver
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    RUNTIME_FAMILY_COMFY,
    ImageBackendCapabilities,
    ImageExecutionRequest,
    ImageExecutionResult,
    configured_comfy_image_keep_warm_seconds,
)
from src.services.runtime_transition_service import (
    RUNTIME_COMFY,
    RuntimeTransitionCoordinator,
    RuntimeTransitionError,
    RuntimeTransitionResult,
)
from src.services.runtime_warm_hold import RuntimeWarmHold, WarmHoldClaim, get_runtime_warm_hold
from src.utils.memory_warnings import append_memory_warning
from src.video.comfy_healthcheck import read_system_stats

logger = logging.getLogger(__name__)

#: Launch flags the image slice requires of the owned ComfyUI (the managed installation adds its own contract flags).
#: Requiring a flag makes ``ComfyProcessManager.ensure_running`` succeed only for a process StableNew launched and owns.
REQUIRED_LAUNCH_FLAGS: tuple[str, ...] = ("--disable-pinned-memory",)
HISTORY_POLL_SECONDS = 0.1  # the poll gap is added to every picture; a /history read is cheap
LIVENESS_REPORT_SECONDS = 5.0
#: How long ComfyUI waits for the next stage of the same job (saving, and detection on the processor, come between).
STAGE_HOLD_SECONDS = 120.0
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_-]+")


class ComfyImageUnavailable(QwenImageProfileError):
    """The profile cannot run here: weights missing or different, or the runtime lacks a node, file or encoder type."""


def _cancelled(token: Any) -> bool:
    checker = getattr(token, "is_cancelled", None)
    try:
        return bool(checker()) if callable(checker) else False
    except Exception:  # noqa: BLE001 - a broken token must not abort a healthy generation
        return False


def _raise_cancelled(message: str) -> None:
    from src.controller.runtime_state import CancellationError

    raise CancellationError(message)


def _name_memory_warning(exc: BaseException, evidence: Mapping[str, Any], request: Any) -> None:
    """Warn, don't block: a failure after a low-memory warning names it (cancellations are left alone)."""

    from src.controller.runtime_state import CancellationError

    if isinstance(exc, CancellationError) or _cancelled(getattr(request, "cancel_token", None)):
        return
    floors = evidence.get("floors")
    if isinstance(floors, Mapping):
        append_memory_warning(exc, floors.get("warnings") or ())


def _safe_component(value: Any, fallback: str) -> str:
    text = _SAFE_NAME.sub("_", str(value or "")).strip("_")
    return text[:64] or fallback


def _sdxl_graph(plan: SdxlComfyPlan) -> ComfySdxlGraph:
    if plan.denoise is not None:
        return SDXL_I2I if plan.variation is None else SDXL_I2I_VARIATION
    return SDXL_T2I if plan.variation is None else SDXL_T2I_VARIATION


class ComfyImageBackend(
    Ideogram46LegMixin, KleinComfyLegMixin, ZImageComfyLegMixin, QwenEditLegMixin, FacePassLegMixin
):
    backend_id = COMFY_IMAGE_BACKEND_ID
    capabilities = ImageBackendCapabilities(
        backend_id=COMFY_IMAGE_BACKEND_ID,
        stage_types=("txt2img",),
        # The SDXL path (PR-IMG-COMFY-381) runs a negative prompt; a frozen Qwen-Image profile still refuses one.
        supports_negative_prompt=True,
        supports_hypernetworks=False,
        runtime_family=RUNTIME_FAMILY_COMFY,
    )
    transition_target = RUNTIME_COMFY

    def __init__(
        self,
        *,
        transition: RuntimeTransitionCoordinator | None = None,
        process_manager: Any = None,
        client_factory: Callable[[str], Any] | None = None,
        installation: Callable[[QwenImageProfile], ComfyInstallationStatus] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
        temp_root: str | None = None,
        poll_seconds: float = HISTORY_POLL_SECONDS,
        family_lookup: Callable[[str], Any] | None = None,
        sdxl_assets: SdxlAssetResolver | None = None,
        lora_resolver: LoraResolver | None = None,
        warm_hold: RuntimeWarmHold | None = None,
        keep_warm_seconds: Callable[[], float] | float | None = None,
    ) -> None:
        self._warm_hold = warm_hold or get_runtime_warm_hold()
        self._keep_warm_seconds = keep_warm_seconds
        self._family_lookup = family_lookup
        self._sdxl_assets = sdxl_assets
        self._lora_resolver = lora_resolver
        self._transition = transition or RuntimeTransitionCoordinator()
        self._injected_process_manager = process_manager
        self._process_manager = process_manager
        self._client_factory = client_factory
        self._installation = installation
        self._clock = clock
        self._sleep = sleep
        self._rng = rng
        self._temp_root = temp_root
        self._poll_seconds = max(0.0, poll_seconds)
        #: The hold armed for a later stage of the running job, not by the keep-warm setting.
        self._job_hold = False

    # -- admission ---------------------------------------------------------------------------------------------

    @staticmethod
    def _require_profile(backend_options: Any, model_name: Any) -> QwenImageProfile:
        from src.image_backends.exact_model_profile import resolve_model_profile

        frozen = resolve_model_profile(backend_options)
        if frozen is not None and not isinstance(frozen, QwenImageProfile):
            raise QwenImageProfileError(
                f"{frozen.display_name} (profile v{frozen.version}) requires the '{frozen.backend_id}' backend; this "
                f"work targets '{COMFY_IMAGE_BACKEND_ID}'. StableNew never switches or falls back between backends."
            )
        if frozen is None:
            raise QwenImageProfileError(
                f"The '{COMFY_IMAGE_BACKEND_ID}' image backend runs only the frozen Qwen-Image profiles; this work "
                "selects an ordinary checkpoint. StableNew never switches or falls back between backends."
            )
        if not qwen_model_matches(frozen, model_name):
            raise QwenImageProfileError(f"{frozen.display_name} requires its exact model selection")
        return frozen

    def validate_njr_intent(self, njr: Any, stage_names: list[str]) -> None:
        """Reject work this backend cannot run before the runner dispatches any stage (pure)."""

        if frozen_qwen_edit_profile(getattr(njr, "backend_options", None)) is not None:
            validate_qwen_edit_njr(njr, list(stage_names))
            return
        if is_ideogram46_selection(
            getattr(njr, "backend_options", None), getattr(njr, "base_model", None)
        ):
            self._validate_ideogram46_njr(njr, list(stage_names))
            return
        if is_klein_comfy_selection(
            getattr(njr, "backend_options", None), getattr(njr, "base_model", None)
        ):
            self._validate_klein_comfy_njr(njr, list(stage_names))
            return
        if is_zimage_comfy_selection(
            getattr(njr, "backend_options", None), getattr(njr, "base_model", None)
        ):
            validate_zimage_comfy_njr(njr, list(stage_names))
            return
        if is_sdxl_comfy_selection(
            getattr(njr, "backend_options", None), getattr(njr, "base_model", None)
        ):
            validate_sdxl_comfy_njr(
                njr,
                list(stage_names),
                family_lookup=self._family_lookup,
                lora_resolver=self._lora_resolver,
            )
            return
        self._require_profile(
            getattr(njr, "backend_options", None), getattr(njr, "base_model", None)
        )
        validate_qwen_image_njr(njr, list(stage_names))
        profile = frozen_qwen_image_profile(getattr(njr, "backend_options", None))
        assert profile is not None
        problems = qwen_lora_selection(
            profile,
            str(getattr(njr, "positive_prompt", "") or ""),
            self._lora_resolver,
            [(tag.name, tag.weight) for tag in getattr(njr, "lora_tags", None) or ()],
        )[0]
        if problems:
            raise QwenImageProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )

    def _qwen_loras(
        self, profile: QwenImageProfile, request: ImageExecutionRequest
    ) -> list[dict[str, Any]]:
        """The job's LoRA files, checked afresh: what they say they fit, where ComfyUI finds them, and their shape."""

        problems, decisions, tags = qwen_lora_selection(
            profile, str(request.prompt), self._lora_resolver
        )
        if tags and not strip_lora_tags(request.prompt):
            problems.append("the prompt has no text besides its LoRA tags")
        files = []
        for tag, decision in zip(tags, decisions, strict=True) if not problems else ():
            try:
                file = (self._sdxl_assets or SdxlAssetResolver()).resolve("lora", tag.name)
            except SdxlAssetError as exc:
                problems.append(str(exc).replace(", or switch the Image backend to Forge", ""))
                continue
            shape = lora_shape_problem(profile, file.path)
            if shape:
                problems.append(f"LoRA '{tag.name}' does not fit this model: {shape}")
            files.append({**file.evidence(), "weight": tag.weight, "fit": decision.as_dict()})
        if problems:
            raise QwenImageProfileError(
                f"{profile.display_name} cannot run this work: " + "; ".join(problems)
            )
        return files

    def _validate_request(
        self, request: ImageExecutionRequest
    ) -> tuple[QwenImageProfile, ComfyImageGraph, QwenImagePlan]:
        profile = self._require_profile(request.backend_options, request.selected_model)
        if request.stage_name != "txt2img":
            raise QwenImageProfileError(f"{profile.display_name} supports only txt2img")
        if request.input_image_path is not None:
            raise QwenImageProfileError(f"{profile.display_name} takes no input image")
        if not str(request.prompt or "").strip():
            raise QwenImageProfileError(f"{profile.display_name} needs a prompt")
        validate_qwen_image_config(
            profile,
            request.stage_config,
            negative=request.negative_prompt,
            model_name=request.selected_model,
        )
        validate_qwen_image_config(
            profile,
            {
                "steps": request.steps,
                "cfg_scale": request.cfg_scale,
                "width": request.width,
                "height": request.height,
            },
        )
        plan = resolve_qwen_image_plan(
            profile,
            width=request.width,
            height=request.height,
            seed=request.seed,
            images=request.image_count,
            rng=self._rng,
            steps=request.steps,
        )
        return profile, graph_for_profile(profile), plan

    # -- execution ---------------------------------------------------------------------------------------------

    def execute(self, pipeline: Any, request: ImageExecutionRequest) -> ImageExecutionResult | None:
        if frozen_qwen_edit_profile(request.backend_options) is not None:
            return self._execute_qwen_edit(pipeline, request)
        if is_ideogram46_selection(request.backend_options, request.selected_model):
            return self._execute_ideogram46(pipeline, request)
        if is_klein_comfy_selection(request.backend_options, request.selected_model):
            return self._execute_klein_comfy(pipeline, request)
        if is_zimage_comfy_selection(request.backend_options, request.selected_model):
            return self._execute_zimage_comfy(pipeline, request)
        if is_sdxl_comfy_selection(request.backend_options, request.selected_model):
            leg = self._execute_face_pass if request.stage_name == ADETAILER else self._execute_sdxl
            try:
                return run_with_embeddings(self, leg, pipeline, request)
            except BaseException:
                # A failed face pass never leaves the ComfyUI of the stage before it running.
                self._job_hold = self._job_hold or request.stage_name == ADETAILER
                self.end_job()
                raise
        profile, graph, plan = self._validate_request(request)
        loras = self._qwen_loras(profile, request)
        variation = comfy_seed_variation.seed_variation_of(request, self._rng)
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} started")
        installation = (
            self._installation(profile)
            if self._installation is not None
            else check_installation(
                profile, model_name=request.selected_model, verify_sha256=True, steps=plan.steps
            )
        )
        if not installation.ready:
            raise ComfyImageUnavailable(
                f"{profile.display_name} is not installed: {installation.summary}"
            )
        transition = self._transition.prepare_for(self.transition_target)
        if not transition.ready:
            raise RuntimeTransitionError(transition)
        evidence: dict[str, Any] = {
            "installation": {
                "paths": dict(installation.paths),
                "sha256_verified": installation.sha256_verified,
                **(
                    {
                        "loader_names": dict(installation.loader_names),
                        "sha256": dict(installation.sha256),
                    }
                    if profile.structural_transformer
                    else {}
                ),
            },
            "lease": transition.to_dict(),
            **({"loras": loras} if loras else {}),
            **variation,
        }
        # Runtime policy: once this job may have touched the managed runtime, the process StableNew owns is released
        # on every exit path; an external or unowned ComfyUI is never stopped. The original error always propagates.
        try:
            result = self._execute_on_runtime(pipeline, request, profile, graph, plan, evidence)
        except BaseException as exc:
            _name_memory_warning(exc, evidence, request)
            self._release_owned_runtime()
            raise
        release = self._release_owned_runtime()
        result.backend_metadata["runtime_release"] = dict(release)
        result.diagnostic_payload["runtime_release"] = dict(release)
        return result

    def _execute_on_runtime(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        profile: QwenImageProfile,
        graph: ComfyImageGraph,
        plan: QwenImagePlan,
        evidence: dict[str, Any],
    ) -> ImageExecutionResult:
        from src.video.comfy_workflow_backend import _actual_runtime_identity

        base_url = self._ensure_owned_runtime()
        client = self._client(base_url)
        installation = evidence["installation"]
        names = installation.get("loader_names", {})
        info = client.get_object_info()
        problems = list(probe_object_info(graph, info, loader_names=names))
        problems += comfy_seed_variation.seed_variation_problems(
            evidence, info, self._process_manager
        )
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
        system_stats = read_system_stats(
            client, self._process_manager, cancel_token=request.cancel_token
        )
        evidence["floors"] = evaluate_floors(profile, system_stats)
        self._emit_memory_warning(pipeline, request, evidence["floors"]["warnings"])
        evidence["actual_runtime"] = _actual_runtime_identity(system_stats)
        job_part = _safe_component(request.job_id, "job")
        name_part = _safe_component(request.image_name, "txt2img")
        prompt_graph = graph.build(
            prompt=strip_lora_tags(request.prompt) if profile.max_loras else str(request.prompt),
            loras=tuple(loras),
            seed=plan.seed,
            width=plan.width,
            height=plan.height,
            filename_prefix=f"stablenew/{job_part}/{name_part}",
            diffusion_model=names.get("diffusion_model", ""),
            vae=names.get("vae", ""),
            negative_prompt=str(request.negative_prompt or ""),
            steps=plan.steps,
        )
        prompt_graph = comfy_seed_variation.with_seed_variation(prompt_graph, evidence)
        prompt_id = str(uuid.uuid4())
        payload = {
            "prompt": prompt_graph,
            "prompt_id": prompt_id,
            "client_id": f"stablenew-{job_part}",
            "extra_data": {"backend_id": self.backend_id, **graph.reference()},
        }
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} was queued")
        # Not retried: a DispatchOutcomeUnknown here means ComfyUI may already be running this prompt.
        returned_id, entry = self._run_prompt(pipeline, request, client, payload, profile)
        job_dir = Path(tempfile.mkdtemp(prefix="stablenew-comfy-image-", dir=self._temp_root))
        try:
            source = self._fetch_output(client, entry, job_dir)
            return self._publish(
                pipeline,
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
                },
            )
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    # -- SDXL txt2img and img2img (PR-IMG-COMFY-381) ---------------------------------------------------------------------

    def _sdxl_plan(self, request: ImageExecutionRequest, pipeline: Any = None) -> SdxlComfyPlan:
        from src.image_backends.comfy_sdxl_profile import SdxlComfyError

        is_img2img = request.stage_name == IMG2IMG
        if request.stage_name != "txt2img" and not is_img2img:
            raise SdxlComfyError(
                "SDXL on the ComfyUI image backend supports only txt2img and img2img"
            )
        if (request.input_image_path is not None) != is_img2img:
            raise SdxlComfyError(
                "SDXL on the ComfyUI image backend takes an input image for img2img only, and needs one there"
            )
        # As on Forge, an img2img stage's own size and negative prompt win over the job's.
        own = stage_settings(request.stage_config) if is_img2img else {}
        provenance = (request.context_metadata or {}).get("provenance")
        names = provenance if isinstance(provenance, Mapping) else {}
        try:
            prompts = resolve_sdxl_prompts(
                str(request.prompt or ""),
                img2img_negative(own, request.negative_prompt, names)
                if is_img2img
                else str(request.negative_prompt or ""),
                config=request.execution_config or {},
                metadata=names,
                global_terms=getattr(pipeline, "_global_prompt_terms", None),
                stage=request.stage_name,
            )
        except ComfySdxlMappingError as exc:
            raise SdxlComfyError(
                f"SDXL on the ComfyUI image backend cannot run this work: {exc}"
            ) from exc
        plan = resolve_sdxl_comfy_plan(
            model_name=request.selected_model,
            stage_config=request.stage_config,
            execution_config=request.execution_config,
            prompt=prompts.positive,
            negative_prompt=prompts.negative,
            sampler=request.sampler,
            scheduler=request.scheduler,
            steps=request.steps,
            cfg_scale=request.cfg_scale,
            width=own.get("width") or request.width,
            height=own.get("height") or request.height,
            stage=request.stage_name,
            stage_chain=request.stage_chain or (),
            seed=request.seed,
            images=request.image_count,
            vae=request.selected_vae,
            embedding_names=tuple(names.get("positive_embeddings") or ()),
            negative_embedding_names=tuple(names.get("negative_embeddings") or ()),
            family_lookup=self._family_lookup,
            rng=self._rng,
            lora_resolver=self._lora_resolver,
        )
        return replace(plan, prompts=prompts)

    def _execute_sdxl(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> ImageExecutionResult | None:
        """Fixed, fail-closed sequence of the SDXL path; the same lease, runtime, dispatch and release as Qwen-Image."""

        label = SDXL_RUN_PROFILE.display_name
        plan = self._sdxl_plan(request, pipeline)
        picture = (
            inspect_input_picture(request.input_image_path, (plan.width, plan.height))
            if plan.denoise is not None
            else None
        )
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {label} started")
        resolver = self._sdxl_assets or SdxlAssetResolver()
        checkpoint, loras, vae = resolver.resolve_all(
            plan.checkpoint, [item.name for item in plan.loras], plan.vae
        )
        warm_key = sdxl_warm_key(self.backend_id)
        claim, transition = self._claim_and_prepare(warm_key)
        evidence: dict[str, Any] = {
            "assets": {
                "checkpoint": checkpoint.evidence(),
                "loras": [
                    {**file.evidence(), "weight": item.weight}
                    for file, item in zip(loras, plan.loras, strict=True)
                ],
                "vae": vae.evidence() if vae is not None else None,
            },
            "lease": transition.to_dict(),
        }
        try:
            result = self._execute_sdxl_on_runtime(
                pipeline,
                request,
                plan,
                (checkpoint, loras, vae),
                evidence,
                picture=picture,
                warm_runtime=claim.warm,
            )
        except BaseException as exc:
            _name_memory_warning(exc, evidence, request)
            self._release_owned_runtime()
            raise
        return self._hold_after_success(result, claim, warm_key, request)

    # -- warm hold (PR-IMG-COMFY-382; the SDXL and Klein paths) -----------------------------------------------------

    def _claim_and_prepare(
        self, key: tuple[str, ...]
    ) -> tuple[WarmHoldClaim, RuntimeTransitionResult]:
        """Claim the idle warm hold, then prepare the runtime; a claimed process is released when that fails.

        The very owned process that served the previous job with this key is reused; anything else held is released first,
        so this job starts as it would have without the hold. ``prepare_for`` ends a still-held slot, so the claim must
        come first.
        """

        claim = self._claim_warm_hold(key)
        try:
            transition = self._transition.prepare_for(self.transition_target)
            if not transition.ready:
                raise RuntimeTransitionError(transition)
        except BaseException:
            self._release_owned_runtime()  # a claimed process is neither held nor used: release it
            raise
        return claim, transition

    def _hold_after_success(
        self,
        result: ImageExecutionResult,
        claim: WarmHoldClaim,
        key: tuple[str, ...],
        request: ImageExecutionRequest | None = None,
    ) -> ImageExecutionResult:
        """Keep the runtime warm for the next job with this key (or release it), and record what happened."""

        chain = tuple(request.stage_chain or ()) if request is not None else ()
        # A later stage of this job uses the same ComfyUI, so it stays up even when keep-warm is off.
        more = bool(chain) and request is not None and request.stage_name in chain[:-1]
        release = self._hold_owned_runtime(key, STAGE_HOLD_SECONDS if more else 0.0)
        self._job_hold = more and release is not None and self._keep_warm_grace() <= 0
        release = release or self._release_owned_runtime()
        result.backend_metadata["runtime_release"] = dict(release)
        result.diagnostic_payload["runtime_release"] = dict(release)
        if claim.status != "none":
            result.backend_metadata["runtime_reuse"] = claim.to_dict()
            result.diagnostic_payload["runtime_reuse"] = claim.to_dict()
        return result

    def end_job(self) -> None:
        """The job is over (or a stage failed): release a ComfyUI that was held only for the job's next stage."""

        if self._job_hold:
            self._job_hold = False
            self._warm_hold.end(reason="the job that kept ComfyUI up between its stages ended")

    def _keep_warm_grace(self) -> float:
        value = self._keep_warm_seconds
        seconds = value() if callable(value) else value
        if seconds is None:
            seconds = configured_comfy_image_keep_warm_seconds()
        try:
            return max(0.0, float(seconds))
        except (TypeError, ValueError):
            return 0.0

    def _owned_running_pid(self) -> int | None:
        """The pid of the ComfyUI StableNew launched and still owns, or ``None`` (external, stopped, unreadable)."""

        try:
            manager = self._resolve_process_manager(SDXL_RUN_PROFILE.display_name)
            if manager.owns_process and manager.is_running() and manager.pid:
                return int(manager.pid)
        except Exception:  # noqa: BLE001 - an unreadable owner is never treated as warm
            return None
        return None

    def _claim_warm_hold(self, key: tuple[str, ...]) -> WarmHoldClaim:
        claim = self._warm_hold.claim(
            runtime=RUNTIME_COMFY, key=key, current_pid=self._owned_running_pid
        )
        if claim.status != "none":
            logger.info("ComfyUI image warm-hold claim for %s: %s", key[1], claim.to_dict())
        return claim

    def _hold_owned_runtime(
        self, key: tuple[str, ...], at_least: float = 0.0
    ) -> dict[str, Any] | None:
        """Arm the warm hold for the owned process that just served a job; ``None`` means release as usual."""

        seconds = max(self._keep_warm_grace(), at_least)
        if seconds <= 0:
            return None
        pid = self._owned_running_pid()
        if pid is None:
            return None  # nothing StableNew owns is running: there is nothing to keep warm

        def release_if_same_process() -> dict[str, Any]:
            if self._owned_running_pid() != pid:
                return {
                    "policy": "keep_warm_between_jobs",
                    "pid": pid,
                    "released": False,
                    "reason": "the held process is no longer the one StableNew owns",
                }
            return self._release_owned_runtime(self._warm_hold.releasing_reason)

        held = self._warm_hold.hold(
            runtime=RUNTIME_COMFY,
            key=key,
            pid=pid,
            seconds=seconds,
            release=release_if_same_process,
        )
        if not held.get("held"):
            logger.info("Warm hold not armed (%s); releasing as usual", held.get("reason"))
            return None
        return {
            "policy": "keep_warm_between_jobs",
            "ownership": "owned",
            "pid": pid,
            "released": False,
            "held": True,
            "idle_release_seconds": seconds,
        }

    def _execute_sdxl_on_runtime(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        plan: SdxlComfyPlan,
        files: tuple[Any, tuple[Any, ...], Any],
        evidence: dict[str, Any],
        *,
        picture: InputPicture | None = None,
        warm_runtime: bool = False,
    ) -> ImageExecutionResult:
        from src.video.comfy_workflow_backend import _actual_runtime_identity
        from src.video.owned_comfy_nodes import load_owned_nodes, owned_node_problem

        profile = SDXL_RUN_PROFILE
        checkpoint, loras, vae = files
        timings = JobTimings()
        with timings.part("runtime_ready"):
            base_url = self._ensure_owned_runtime(profile.display_name, warm=warm_runtime)
        client = self._client(base_url)
        with timings.part("object_info"):
            info, reused = comfy_warm_reuse.object_info(
                client,
                warm=warm_runtime,
                pid=self._owned_running_pid(),
                paths=[file.path for file in (checkpoint, *loras, vae) if file is not None],
            )
        evidence["object_info_reused"] = reused
        problems: list[str] = []

        def listed(node_class: str, input_name: str, file: Any) -> str:
            spelling = (
                listed_option(info, node_class, input_name, file.comfy_name)
                if isinstance(info, Mapping)
                else None
            )
            if spelling is None:
                problems.append(
                    f"ComfyUI does not list '{file.comfy_name}' for {node_class}.{input_name}"
                )
                return str(file.comfy_name)
            return spelling

        job_part = _safe_component(request.job_id, "job")
        name_part = _safe_component(request.image_name, "txt2img")
        slots = SdxlGraphSlots(
            checkpoint=listed("CheckpointLoaderSimple", "ckpt_name", checkpoint),
            positive=plan.positive,
            negative=plan.negative,
            seed=plan.seed,
            steps=plan.steps,
            cfg=plan.cfg_scale,
            sampler=plan.sampling.sampler,
            scheduler=plan.sampling.scheduler,
            width=plan.width,
            height=plan.height,
            clip_skip=plan.clip_skip,
            loras=tuple(
                (listed("LoraLoader", "lora_name", file), item.weight)
                for file, item in zip(loras, plan.loras, strict=True)
            ),
            vae=listed("VAELoader", "vae_name", vae) if vae is not None else "",
            filename_prefix=f"stablenew/{job_part}/{name_part}",
            variation=plan.variation,
            input_image=picture.upload_name if picture is not None else "",
            start_step=plan.start_step,
        )
        graph = _sdxl_graph(plan)
        prompt_graph = graph.build(slots)
        problems.extend(probe_sdxl_graph(prompt_graph, graph.required_node_classes, info))
        if graph.varies and isinstance(info, Mapping):
            problem = owned_node_problem(
                info,
                SDXL_VARIATION_NODE,
                SDXL_VARIATION_FILE,
                getattr(self._process_manager, "launched_owned_nodes", None) or {},
                load_owned_nodes(),
            )
            if problem:
                problems.append(f"{SDXL_VARIATION_NODE}: {problem}")
        if problems:
            raise ComfyImageUnavailable(
                f"{profile.display_name} cannot run on this ComfyUI: "
                + "; ".join(dict.fromkeys(problems))
            )
        with timings.part("system_stats"):
            system_stats = read_system_stats(
                client, self._process_manager, cancel_token=request.cancel_token
            )
        # A warm-claimed runtime already holds this job's model, so "free VRAM" is lower by design (see evaluate_floors).
        evidence["floors"] = evaluate_floors(profile, system_stats, resident_model_ok=warm_runtime)
        self._emit_memory_warning(pipeline, request, evidence["floors"]["warnings"])
        evidence["actual_runtime"] = _actual_runtime_identity(system_stats)
        prompt_id = str(uuid.uuid4())
        payload = {
            "prompt": prompt_graph,
            "prompt_id": prompt_id,
            "client_id": f"stablenew-{job_part}",
            "extra_data": {"backend_id": self.backend_id, **graph.reference()},
        }
        if picture is not None and not _cancelled(request.cancel_token):
            with timings.part("upload"):
                prompt_graph["40"]["inputs"]["image"] = upload_input_picture(
                    client, picture, self._temp_root
                )
            evidence["input_picture"] = picture.evidence()
        if _cancelled(request.cancel_token):
            _raise_cancelled(f"Cancelled before {profile.display_name} was queued")
        # Not retried: a DispatchOutcomeUnknown here means ComfyUI may already be running this prompt.
        with timings.part("generate"):
            returned_id, entry = self._run_prompt(pipeline, request, client, payload, profile)
        job_dir = Path(tempfile.mkdtemp(prefix="stablenew-comfy-image-", dir=self._temp_root))
        try:
            with timings.part("download"):
                source = self._fetch_output(client, entry, job_dir)
            with timings.part("publish"):
                result = self._publish_sdxl(
                    request,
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

    def _publish_sdxl(
        self,
        request: ImageExecutionRequest,
        plan: SdxlComfyPlan,
        source: Path,
        evidence: Mapping[str, Any],
    ) -> ImageExecutionResult:
        target, manifest_path, run_dir, base_name = self._prepare_target(
            request, source, (plan.width, plan.height)
        )
        profile = SDXL_RUN_PROFILE
        graph = _sdxl_graph(plan)
        sampled: dict[str, Any] = {}
        input_paths: dict[str, Any] = {}
        if plan.denoise is not None:
            sampled = {"start_step": plan.start_step, "steps_run": plan.steps_run}
            input_paths = {
                key: str(request.input_image_path) for key in ("source_image_path", "input_image")
            }
        seeds = {
            "subseed": plan.subseed,
            "subseed_strength": plan.subseed_strength,
            "seed_resize_from_h": plan.seed_resize_from_h,
            "seed_resize_from_w": plan.seed_resize_from_w,
        }
        config = {
            "model": plan.checkpoint,
            "steps": plan.steps,
            "width": plan.width,
            "height": plan.height,
            "sampler_name": plan.sampler_label,
            "scheduler": plan.scheduler_label,
            "cfg_scale": plan.cfg_scale,
            "clip_skip": plan.clip_skip,
            "seed": plan.seed,
            **seeds,
            "vae": plan.vae,
            **({"denoising_strength": plan.denoise} if plan.denoise is not None else {}),
        }
        metadata: dict[str, Any] = {
            "name": target.stem,
            "stage": request.stage_name,
            **input_paths,
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "job_id": request.job_id,
            "image_backend_id": self.backend_id,
            "model": plan.checkpoint,
            "model_identity": {"checkpoint_sha256": evidence["assets"]["checkpoint"]["sha256"]},
            "original_prompt": request.prompt,
            "final_prompt": plan.positive,
            "original_negative_prompt": request.negative_prompt,
            "final_negative_prompt": plan.negative,
            **(plan.prompts.records if plan.prompts is not None else {}),
            "path": str(target),
            "output_path": str(target),
            "seed": plan.seed,
            "actual_seed": plan.seed,
            "requested_seed": plan.requested_seed if plan.requested_seed is not None else -1,
            "all_seeds": [plan.seed],
            **seeds,
            "actual_subseed": plan.subseed,
            "requested_subseed": plan.requested_subseed,
            "all_subseeds": [plan.subseed],
            "comfy_sdxl": {
                "graph": graph.reference(),
                "comfy_sampler": plan.sampling.sampler,
                "comfy_scheduler": plan.sampling.scheduler,
                **sampled,
                "approximations": list(plan.sampling.approximations),
                "embeddings": list(plan.embeddings),
                **dict(evidence),
            },
            "config": config,
            "expected_images": 1,
            "returned_images": 1,
            "saved_images": 1,
            "partial_success": False,
        }
        return self._finish_publish(
            request,
            source,
            target,
            manifest_path,
            run_dir,
            base_name,
            metadata,
            {
                "backend_id": self.backend_id,
                "executor": "comfy_image_backend",
                "model_profile": profile.reference(),
                "graph": graph.reference(),
                "prompt_id": evidence.get("prompt_id"),
            },
        )

    def _client(self, base_url: str) -> Any:
        if self._client_factory is not None:
            return self._client_factory(base_url)
        from src.video.comfy_api_client import ComfyApiClient

        return ComfyApiClient(base_url=base_url)

    # -- runtime ownership --------------------------------------------------------------------------------------

    def _resolve_process_manager(self, label: str = "Qwen-Image") -> Any:
        """The injected manager, else the registered global Comfy owner, else the last one used, else a new one.

        The global owner wins over a remembered one: another feature (video) may hold the live owned ComfyUI, and a
        second manager would only be refused when it tried to launch on the occupied port. Construction stays in the
        video backend module, the one production construction site for ``ComfyProcessManager``.
        """

        if self._injected_process_manager is not None:
            return self._injected_process_manager
        from src.video.comfy_process_manager import get_global_comfy_process_manager

        manager = get_global_comfy_process_manager() or self._process_manager
        if manager is None:
            from src.video.comfy_workflow_backend import shared_comfy_process_manager

            manager = shared_comfy_process_manager()
            if manager is None:
                raise ComfyImageUnavailable(
                    f"{label} needs a StableNew-managed ComfyUI launch configuration (Settings: ComfyUI)"
                )
        # Remember the owner across release/relaunch cycles, as the video backend does.
        self._process_manager = manager
        return manager

    def _ensure_owned_runtime(self, label: str = "Qwen-Image", *, warm: bool = False) -> str:
        """``warm``: the warm hold handed this job the process that served the last one."""

        from src.video.comfy_process_manager import (
            ComfyAutostartOff,
            ComfyLaunchFailed,
            ComfyStartupError,
        )

        manager = self._resolve_process_manager(label)
        config = getattr(manager, "config", None)
        base_url = str(getattr(config, "base_url", "") or "http://127.0.0.1:8188").rstrip("/")
        # Without the full health check (it reads all of /object_info): the job's /system_stats request, made before
        # anything is queued, is the proof that the server still answers.
        serves_ready = getattr(manager, "serves_ready", None)
        if warm and serves_ready is not None and serves_ready(required_flags=REQUIRED_LAUNCH_FLAGS):
            return base_url
        if (
            config is not None
            and not getattr(config, "autostart_enabled", False)
            and not manager.is_running()
        ):
            raise ComfyAutostartOff(
                f"{label} requires a StableNew-owned ComfyUI, but automatic ComfyUI start is off"
            )
        # A required flag makes ensure_running refuse to adopt an external ComfyUI on the configured endpoint.
        if not manager.ensure_running(required_flags=REQUIRED_LAUNCH_FLAGS):
            raise ComfyLaunchFailed("The StableNew-owned ComfyUI did not become healthy")
        if not getattr(manager, "owns_process", False):
            raise ComfyStartupError(
                f"{label} runs only on a ComfyUI that StableNew launched and owns; an external ComfyUI is never used"
            )
        return base_url

    def _release_owned_runtime(
        self, reason: str = "released by the image backend"
    ) -> dict[str, Any]:
        """Stop the managed ComfyUI only when StableNew owns its process; report what happened. Never raises."""

        comfy_warm_reuse.forget()
        manager = self._process_manager
        report: dict[str, Any] = {"policy": "release_owned_runtime_after_job"}
        if manager is None:
            return {**report, "ownership": "none", "released": False}
        try:
            owned, pid = bool(manager.owns_process), manager.pid
        except Exception as exc:  # noqa: BLE001 - an unreadable owner is never stopped
            return {
                **report,
                "ownership": "unknown",
                "released": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
            }
        if not owned:
            return {**report, "ownership": "not_owned", "released": False}
        try:
            manager.stop(reason=reason)
            released = not bool(manager.is_running())
        except Exception as exc:  # noqa: BLE001 - report; never escalate to other processes
            return {**report, "ownership": "owned", "pid": pid, "released": False,
                    "error": f"{type(exc).__name__}: {exc}"[:300]}  # fmt: skip
        return {**report, "ownership": "owned", "pid": pid, "released": released}

    # -- observation and cancellation ------------------------------------------------------------------------------

    def _run_prompt(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        client: Any,
        payload: Mapping[str, Any],
        profile: Any,
    ) -> tuple[str, dict[str, Any]]:
        """Queue one prompt and wait for it; its id and its history entry.  The progress socket only feeds
        ``comfy_stall``; it is open before the prompt is queued, so no event is missed."""

        from src.video.comfy_progress import progress_socket, prompt_progress

        with progress_socket(client, str(payload["client_id"]), pipeline) as stream:
            response = client.queue_prompt(payload)
            prompt_id = str((response or {}).get("prompt_id") or "").strip()
            if not prompt_id:
                raise ComfyImageExecutionError(
                    "no_prompt_id", "ComfyUI accepted the graph but returned no prompt id"
                )
            progress = prompt_progress(stream, prompt_id, payload["prompt"], clock=self._clock)
            entry = self._wait_for_history(pipeline, request, client, prompt_id, profile, progress)
        return prompt_id, entry

    def _wait_for_history(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        client: Any,
        prompt_id: str,
        profile: Any,
        progress: Any = None,
    ) -> dict[str, Any]:
        from src.api.http_transport import DispatchOutcomeUnknown
        from src.video.comfy_stall import picture_stall_watch, prompt_state
        from src.video.comfy_workflow_backend import (
            HistoryPollRetry,
            _history_entry_from_payload,
            _history_failed,
            _history_failure_detail,
            _history_nonterminal,
            _history_ready,
            _owned_comfy_exited,
            _queue_membership,
        )

        started = self._clock()
        limit = profile.resources.history_timeout_seconds
        deadline = started + limit
        stall = picture_stall_watch(limit, pipeline, request.job_id)

        def fail_if_stuck(reason: str | None) -> None:
            if reason is not None:
                self._cancel_prompt(client, prompt_id)
                raise ComfyImageExecutionError(
                    "timeout",
                    f"Gave up on {profile.display_name} (prompt_id '{prompt_id}') after "
                    f"{self._clock() - started:.0f} s: {reason}",
                )

        last_report: float | None = None
        retry = HistoryPollRetry(profile.display_name, prompt_id)
        while self._clock() < deadline:
            if _cancelled(request.cancel_token):
                self._cancel_prompt(client, prompt_id)
                _raise_cancelled(f"{profile.display_name} cancelled (prompt_id '{prompt_id}')")
            try:
                payload = client.get_history(prompt_id)
            except DispatchOutcomeUnknown as exc:
                # An unanswered status poll is retried until the deadline (see HistoryPollRetry).
                if _owned_comfy_exited(self._process_manager):
                    raise ComfyImageExecutionError(
                        "runtime_exited",
                        f"ComfyUI exited while running {profile.display_name} (prompt_id '{prompt_id}')",
                    ) from exc
                fail_if_stuck(stall.unanswered(progress, self._clock()))
                backoff = retry.record(exc, self._clock())
                self._sleep(max(0.0, min(backoff, deadline - self._clock())))
                continue
            retry.answered()
            entry = _history_entry_from_payload(dict(payload or {}), prompt_id)
            if entry is not None and _history_failed(entry):
                detail = _history_failure_detail(entry)
                raise ComfyImageExecutionError(
                    "execution_error",
                    f"ComfyUI failed {profile.display_name} (prompt_id '{prompt_id}')"
                    + (f": {detail}" if detail else ""),
                )
            if entry is not None and _history_ready(entry):
                return entry
            if progress is not None:
                progress.poll()
            now = self._clock()
            if last_report is None or now - last_report >= LIVENESS_REPORT_SECONDS:
                state = (
                    "running"
                    if entry is not None and _history_nonterminal(entry)
                    else prompt_state(
                        client, prompt_id, _queue_membership, in_history=entry is not None
                    )
                )
                if state in ("running", "pending"):
                    last_report = now
                    self._emit_liveness(pipeline, request, profile, now - started)
                fail_if_stuck(stall.saw_state(state, now))
            fail_if_stuck(stall.saw_progress(progress, now))
            self._sleep(self._poll_seconds)
        self._cancel_prompt(client, prompt_id)
        raise ComfyImageExecutionError(
            "timeout",
            f"{profile.display_name} took longer than {limit:.0f} s; its prompt was stopped"
            + stall.last_known()
            + retry.timeout_detail(),
        )

    @staticmethod
    def _cancel_prompt(client: Any, prompt_id: str) -> None:
        """Best-effort, bounded stop of the one prompt this job queued; never raises, never touches another prompt."""

        from src.video.comfy_workflow_backend import _queue_membership

        try:
            state = _queue_membership(client.get_queue(), prompt_id)
            if state == "running":
                client.interrupt(prompt_id)
            elif state == "pending":
                client.delete_from_queue([prompt_id])
        except Exception as exc:  # noqa: BLE001 - cancellation must proceed even if ComfyUI is unreachable
            logger.warning("Could not ask ComfyUI to stop prompt %s: %s", prompt_id, exc)

    @staticmethod
    def _emit_memory_warning(
        pipeline: Any, request: ImageExecutionRequest, warnings: Sequence[str]
    ) -> None:
        """Show a low-memory warning on the job's status line once, before dispatch (best effort)."""

        emit = getattr(pipeline, "_emit_status_update", None)
        if not warnings or not callable(emit) or not request.job_id:
            return
        try:
            emit(
                {
                    "job_id": request.job_id,
                    "current_stage": "txt2img",
                    "stage_detail": "Warning, running anyway: " + " ".join(warnings),
                }
            )
        except Exception:  # noqa: BLE001 - observability must never stop the job
            logger.debug("Could not show the low-memory warning on the status line", exc_info=True)

    @staticmethod
    def _emit_liveness(
        pipeline: Any, request: ImageExecutionRequest, profile: Any, elapsed: float
    ) -> None:
        """Execution liveness through the runner's status path; no step count or percentage is invented."""

        emit = getattr(pipeline, "_emit_status_update", None)
        if not callable(emit) or not request.job_id:
            return
        try:
            emit(
                {
                    "job_id": request.job_id,
                    "current_stage": "txt2img",
                    "stage_detail": f"{profile.display_name}: executing ({int(elapsed)}s)",
                }
            )
        except Exception:  # noqa: BLE001 - observability must never abort the wait
            logger.debug("Qwen-Image liveness emit failed", exc_info=True)

    # -- outputs ----------------------------------------------------------------------------------------------

    @staticmethod
    def _fetch_output(
        client: Any, entry: Mapping[str, Any], job_dir: Path, *, save_node: str = SAVE_NODE_ID
    ) -> Path:
        from src.video.comfy_workflow_backend import _is_generated_output

        outputs = entry.get("outputs")
        node = outputs.get(save_node) if isinstance(outputs, Mapping) else None
        images = node.get("images") if isinstance(node, Mapping) else None
        generated = [
            item for item in images or () if isinstance(item, Mapping) and item.get("filename")
            and _is_generated_output(item)
        ]  # fmt: skip
        if len(generated) != 1:
            raise ComfyImageExecutionError(
                "wrong_output_count",
                f"ComfyUI returned {len(generated)} generated images; exactly one was expected",
            )
        descriptor = generated[0]
        name = Path(str(descriptor["filename"])).name
        if not name.lower().endswith(".png"):
            raise ComfyImageExecutionError(
                "unexpected_output", f"ComfyUI returned an unexpected output file: {name}"
            )
        return Path(
            client.download_view(
                name,
                job_dir / name,
                subfolder=str(descriptor.get("subfolder") or ""),
                file_type=str(descriptor.get("type") or "output"),
            )
        )

    def _publish(
        self,
        pipeline: Any,
        request: ImageExecutionRequest,
        profile: QwenImageProfile,
        graph: ComfyImageGraph,
        plan: QwenImagePlan,
        source: Path,
        evidence: Mapping[str, Any],
    ) -> ImageExecutionResult:
        target, manifest_path, run_dir, base_name = self._prepare_target(
            request, source, (plan.width, plan.height)
        )
        model_name = (
            str(request.selected_model) if profile.structural_transformer else profile.model_name
        )
        files = (
            evidence["installation"]["sha256"]
            if profile.structural_transformer
            else {asset.filename: asset.sha256 for asset in profile.assets}
        )
        metadata: dict[str, Any] = {
            "name": target.stem,
            "stage": "txt2img",
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "job_id": request.job_id,
            "image_backend_id": self.backend_id,
            "model": model_name,
            "model_profile": profile.reference(),
            "model_identity": {
                "repo_id": profile.repo_id,
                "revision": profile.revision,
                "files": files,
            },
            "original_prompt": request.prompt,
            "final_prompt": request.prompt,
            "original_negative_prompt": str(request.negative_prompt or ""),
            "final_negative_prompt": str(request.negative_prompt or ""),
            "path": str(target),
            "output_path": str(target),
            "seed": plan.seed,
            "actual_seed": plan.seed,
            "requested_seed": plan.requested_seed if plan.requested_seed is not None else -1,
            "all_seeds": [plan.seed],
            "qwen_image": {
                "graph": graph.reference(),
                "licence": profile.licence,
                "steps": plan.steps or profile.steps,
                "width": plan.width,
                "height": plan.height,
                **dict(evidence),
            },
            "config": {
                "model": model_name,
                "steps": plan.steps or profile.steps,
                "width": plan.width,
                "height": plan.height,
                "sampler_name": profile.sampler,
                "scheduler": profile.scheduler,
                "cfg_scale": profile.cfg_for(plan.steps),
                "seed": plan.seed,
            },
            "expected_images": 1,
            "returned_images": 1,
            "saved_images": 1,
            "partial_success": False,
        }
        comfy_seed_variation.record_seed_variation(metadata, evidence)
        return self._finish_publish(
            request,
            source,
            target,
            manifest_path,
            run_dir,
            base_name,
            metadata,
            {
                "backend_id": self.backend_id,
                "executor": "comfy_image_backend",
                "model_profile": profile.reference(),
                "graph": graph.reference(),
                "prompt_id": evidence.get("prompt_id"),
            },
        )

    def _prepare_target(
        self, request: ImageExecutionRequest, source: Path, expected_size: tuple[int, int]
    ) -> tuple[Path, Path, Path, str]:
        """Check the downloaded image, then choose its target, manifest and run directory."""

        from PIL import Image

        from src.utils.file_io import get_unique_output_path

        try:
            with Image.open(source) as image:
                size = image.size
        except Exception as exc:  # noqa: BLE001 - an unreadable file is a failed job, not a partial success
            raise ComfyImageExecutionError(
                "unreadable_output", f"ComfyUI's output image is unreadable: {exc}"
            ) from exc
        if size != expected_size:
            raise ComfyImageExecutionError(
                "wrong_output_size",
                f"ComfyUI returned a {size[0]}x{size[1]} image; {expected_size[0]}x{expected_size[1]} was requested",
            )
        refuse_black_picture(source, request)
        output_dir = Path(request.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        base_name = str(request.image_name or "txt2img")
        run_dir = output_dir.parent if output_dir.name in {"txt2img"} else output_dir
        target = get_unique_output_path(output_dir / f"{base_name}.png")
        return target, output_dir / "manifests" / f"{target.stem}.json", run_dir, base_name

    def _finish_publish(
        self,
        request: ImageExecutionRequest,
        source: Path,
        target: Path,
        manifest_path: Path,
        run_dir: Path,
        base_name: str,
        metadata: dict[str, Any],
        backend_metadata: dict[str, Any],
    ) -> ImageExecutionResult:
        """Write the PNG with StableNew's embedded metadata, the manifest and the typed result (shared by both paths)."""

        from src.pipeline.artifact_contract import artifact_manifest_payload
        from src.utils.atomic_io import atomic_write_json

        self._save_png(source, target, run_dir, metadata, request)
        metadata["artifact"] = artifact_manifest_payload(
            stage=request.stage_name,
            image_or_output_path=target,
            manifest_path=manifest_path,
            output_paths=[str(target)],
            job_id=request.job_id,
        )
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(manifest_path, metadata, indent=2, ensure_ascii=False)
        result = {
            **metadata,
            "name": base_name,
            "all_paths": [str(target)],
            "manifest_path": str(manifest_path),
        }
        return ImageExecutionResult.from_stage_result(
            backend_id=self.backend_id,
            stage_name=request.stage_name,
            result=result,
            backend_metadata=backend_metadata,
        )

    @staticmethod
    def _save_png(
        source: Path,
        target: Path,
        run_dir: Path,
        metadata: dict[str, Any],
        request: ImageExecutionRequest,
    ) -> None:
        """Re-save ComfyUI's PNG with StableNew's embedded metadata contract (pixels unchanged; Comfy's own text
        chunks, which carry the full graph, are not copied)."""

        from PIL import Image, PngImagePlugin

        from src.utils.image_metadata import build_contract_kv, build_payload_from_manifest

        with Image.open(source) as image:
            image.load()
            payload = build_payload_from_manifest(
                image_path=target,
                run_dir=run_dir,
                stage=request.stage_name,
                manifest=metadata,
                image_size=image.size,
            )
            payload.setdefault("job_id", request.job_id or "")
            kv = build_contract_kv(
                payload,
                job_id=str(request.job_id or ""),
                run_id=run_dir.name,
                stage=request.stage_name,
                created_utc=datetime.now(UTC).isoformat(),
            )
            info = PngImagePlugin.PngInfo()
            for key, value in kv.items():
                info.add_itxt(str(key), str(value), zip=False)
            image.save(target, pnginfo=info)


__all__ = [
    "REQUIRED_LAUNCH_FLAGS",
    "ComfyImageBackend",
    "ComfyImageExecutionError",
    "ComfyImageUnavailable",
]
