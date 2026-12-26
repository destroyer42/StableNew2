"""Shared WebUI-family image backend: one StableNew stage translation for A1111 and Forge.

A1111 and Forge expose the same ``/sdapi/v1`` generation contract and share StableNew's executor
(``Pipeline.run_*_stage``), so the neutral-intent -> executor-config translation below is the
mechanically identical logic that the A1111 adapter has always owned, extracted unchanged and pinned
by the A1111 parity tests. The two identities differ only in (a) their durable backend id /
capabilities, (b) the StableNew runtime-transition target they claim, and (c) the read-only runtime
identity guard that runs before any generation dispatch.  Transport differences live in the client
(``ForgeWebUIClient``), never here, and nothing in this module knows Forge API field names.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

from src.api.webui_identity_attestation import (
    IdentityDecision,
    ManagedWebUIIdentityAttestor,
    default_attestor,
    verify_backend_runtime_identity,
)
from src.conditioning.openpose import SLOT_FIELD as OPENPOSE_FIELD
from src.generation_profiles.contract import RECIPE_FLOW_SHIFT
from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.forge_controlnet import declared as openpose_declared
from src.image_backends.forge_controlnet import validate_openpose_intent
from src.image_backends.forge_klein_profile import KleinProfileError
from src.image_backends.image_backend_types import (
    ImageBackendCapabilities,
    ImageExecutionRequest,
    ImageExecutionResult,
)
from src.image_backends.masked_inpaint import validate_frozen_mask_target
from src.pipeline.adetailer_localized import (
    LOCALIZED_ONLY,
    LocalizedRefinementError,
    execution_mode,
)
from src.pipeline.card_settings import HIRES_MODEL_KEY
from src.pipeline.hires_steps_limit import allowed_hires_steps
from src.pipeline.image_performance import timed_step
from src.services.runtime_transition_service import (
    RuntimeTransitionCoordinator,
    RuntimeTransitionError,
)

logger = logging.getLogger(__name__)

_LORA_MARK = re.compile(r"<\s*(?:lora|lyco)\s*:", re.IGNORECASE)


class WebUIFamilyImageBackend:
    """Base for backends that drive the WebUI-family executor; subclasses set the identity."""

    backend_id: str
    capabilities: ImageBackendCapabilities
    #: StableNew runtime-transition target claimed before dispatch (never a model/family name).
    transition_target: str

    def __init__(
        self,
        *,
        transition: RuntimeTransitionCoordinator | None = None,
        identity_attestor: ManagedWebUIIdentityAttestor | None = None,
    ) -> None:
        self._transition = transition or RuntimeTransitionCoordinator()
        self._identity_attestor = identity_attestor or default_attestor()
        #: Why the most recent identity guard allowed a stage (diagnostics; never an authority).
        self.last_identity_decision: IdentityDecision | None = None

    @staticmethod
    def _stage_executor_config(request: ImageExecutionRequest) -> dict[str, Any]:
        """Translate neutral stage intent to the legacy executor configuration."""

        config = dict(request.stage_config or {})
        execution = dict(request.execution_config or {})
        extra = config.pop("extra", {})
        if isinstance(extra, Mapping):
            config.update(extra)
        if request.stage_name == "adetailer":
            config.pop("adetailer_checkpoint_model", None)
            config["model"] = request.selected_model
            config["sd_model_checkpoint"] = request.selected_model
        elif request.selected_model:
            config["model"] = request.selected_model
            config["sd_model_checkpoint"] = request.selected_model
        if request.selected_vae:
            config["vae"] = request.selected_vae
            config["sd_vae"] = request.selected_vae
            config["vae_name"] = request.selected_vae
        if request.sampler:
            config["sampler_name"] = request.sampler
        if request.scheduler:
            config["scheduler"] = request.scheduler
        if request.stage_name == "img2img" and "txt2img" in request.stage_chain:
            # The stage redraws the job's own picture: without a size of its own it keeps the job's.
            for key, size in (("width", request.width), ("height", request.height)):
                if size and not config.get(key):
                    config[key] = size
        if request.steps is not None:
            config["steps"] = request.steps
        if request.cfg_scale is not None:
            config["cfg_scale"] = request.cfg_scale
        if request.seed is not None:
            config["seed"] = request.seed
        if "pipeline" in execution:
            config["pipeline"] = execution["pipeline"]
        for key in (
            "global_positive_prompt",
            "global_negative_prompt",
            "global_prompt_policy_source",
            "prompt_optimizer",
        ):
            if key in execution:
                config[key] = execution[key]
        if request.stage_name == "img2img":
            # The stage's own variation seed, else the job's (what the picture was made with).
            for key in ("subseed", "subseed_strength"):
                if config.get(key) is None and execution.get(key) is not None:
                    config[key] = execution[key]
        return config

    @classmethod
    def _txt2img_executor_config(cls, request: ImageExecutionRequest) -> dict[str, Any]:
        """Build the existing WebUI txt2img executor payload from neutral intent."""

        execution = dict(request.execution_config or {})
        provenance = dict(request.context_metadata.get("provenance") or {})
        config = {
            "prompt": request.prompt,
            "negative_prompt": request.negative_prompt,
            "model": request.selected_model,
            "sampler_name": request.sampler,
            "steps": request.steps or 20,
            "cfg_scale": request.cfg_scale or 7.5,
            "width": request.width or 1024,
            "height": request.height or 1024,
            # WebUI transport batching is adapter-private.
            "batch_size": 1,
            "n_iter": max(1, int(request.image_count or 1)),
        }
        if request.scheduler:
            config["scheduler"] = request.scheduler
        shift = (request.stage_config.get("extra") or {}).get(RECIPE_FLOW_SHIFT)
        if shift is not None:
            config[RECIPE_FLOW_SHIFT] = shift

        if execution.get("enable_hr"):
            config["enable_hr"] = execution["enable_hr"]
            config["hr_scale"] = execution.get("hr_scale", 2.0)
            config["hr_upscaler"] = execution.get("hr_upscaler", "Latent")
            config["hr_second_pass_steps"] = allowed_hires_steps(
                execution.get("hr_second_pass_steps", 0)
            )
            config["denoising_strength"] = execution.get("denoising_strength", 0.7)
            for key in (
                "hr_resize_x",
                "hr_resize_y",
                "hires_use_base_model",
                "hr_checkpoint_name",
                HIRES_MODEL_KEY,
            ):
                if execution.get(key) is not None:
                    config[key] = execution[key]
        if execution.get("use_refiner") and execution.get("refiner_checkpoint"):
            config["use_refiner"] = True
            config["refiner_checkpoint"] = execution["refiner_checkpoint"]
            config["refiner_switch_at"] = execution.get("refiner_switch_at", 0.8)

        for key in (
            "clip_skip",
            "seed",
            "subseed",
            "subseed_strength",
            "seed_resize_from_h",
            "seed_resize_from_w",
            "restore_faces",
            "tiling",
            "do_not_save_samples",
            "do_not_save_grid",
            "vae",
        ):
            if key in execution:
                config[key] = execution[key]
            elif key in provenance:
                config[key] = provenance[key]
        if request.seed is not None:
            config["seed"] = request.seed
        if request.selected_vae:
            config["vae"] = request.selected_vae
        if "pipeline" in execution:
            config["pipeline"] = execution["pipeline"]
        for key in (
            "global_positive_prompt",
            "global_negative_prompt",
            "global_prompt_policy_source",
            "prompt_optimizer",
        ):
            if key in execution:
                config[key] = execution[key]
        if request.stage_config.get("adaptive_refinement"):
            config["adaptive_refinement"] = request.stage_config["adaptive_refinement"]
        if openpose_declared(execution):
            # Not every execution field is forwarded here: structural conditioning must be carried explicitly or the
            # executor would never see it (admission and the wire step both read this key).
            config[OPENPOSE_FIELD] = dict(execution[OPENPOSE_FIELD])
        if execution.get("controlnet_units") is not None:
            config["controlnet_units"] = execution["controlnet_units"]
        return {key: value for key, value in config.items() if value is not None}

    # -- Identity-specific hooks (no-ops here; ``ForgeWebUIImageBackend`` overrides for model profiles) --

    #: MFP-A seams (tests inject them): the SDXL LoRA resolver and the checkpoint family lookup.
    sdxl_lora_resolver: Any = None
    sdxl_family_lookup: Any = None

    def _enforce_sdxl_loras(self, prompt: Any, model_name: Any) -> None:
        """The SDXL LoRA limits and fit rule, for a checkpoint the registry says is SDXL (others are untouched)."""

        text = str(prompt or "")
        if _LORA_MARK.search(text) is None:
            return
        from src.image_backends.sdxl_lora_fit import (
            default_resolver,
            enforce_sdxl_loras,
            is_sdxl_checkpoint,
        )

        if not is_sdxl_checkpoint(model_name, self.sdxl_family_lookup):
            return
        enforce_sdxl_loras(
            text,
            resolver=self.sdxl_lora_resolver or default_resolver(),
            model_name=str(model_name or ""),
            where="SDXL",
        )

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """A subclass that overrides ``validate_njr_intent`` (Forge) still gets the SDXL LoRA check, first."""

        super().__init_subclass__(**kwargs)
        inner = cls.__dict__.get("validate_njr_intent")
        if inner is None:
            return

        def validate_njr_intent(self: Any, njr: Any, stage_names: list[str]) -> None:
            self._enforce_sdxl_loras(
                getattr(njr, "positive_prompt", ""), getattr(njr, "base_model", "")
            )
            inner(self, njr, stage_names)

        validate_njr_intent.__doc__ = inner.__doc__
        cls.validate_njr_intent = validate_njr_intent  # type: ignore[method-assign]

    def _reject_foreign_model_profile(self, backend_options: Any) -> None:
        """A model profile is only meaningful on the backend it was qualified for."""

        profile = resolve_model_profile(backend_options)
        if profile is not None and profile.backend_id != self.backend_id:
            raise KleinProfileError(
                f"{profile.display_name} (profile v{profile.version}) requires the "
                f"'{profile.backend_id}' backend; this work targets '{self.backend_id}'. "
                "StableNew never switches or falls back between backends."
            )

    def validate_njr_intent(self, njr: Any, stage_names: list[str]) -> None:
        """Reject work this backend cannot run, before the runner dispatches any stage."""

        self._reject_foreign_model_profile(getattr(njr, "backend_options", None))
        self._enforce_sdxl_loras(
            getattr(njr, "positive_prompt", ""), getattr(njr, "base_model", "")
        )
        if "adetailer" in stage_names:
            for stage in getattr(njr, "stage_chain", None) or ():
                if getattr(stage, "stage_type", None) == "adetailer" and getattr(
                    stage, "enabled", False
                ):
                    self._require_adetailer_mode_supported(getattr(stage, "extra", None))
        from src.image_backends.forge_controlnet_units import validate_intent

        validate_intent(getattr(njr, "config", None), stage_names, backend_id=self.backend_id)
        validate_frozen_mask_target(
            str(getattr(njr, "base_model", "") or ""),
            {"image": {"backend_id": self.backend_id}},
            getattr(njr, "config", None) or {},
            stage_names,
        )
        validate_openpose_intent(
            getattr(njr, "config", None),
            stage_names,
            backend_id=self.backend_id,
            backend_supported=self.capabilities.supports_openpose_conditioning,
        )

    def _require_adetailer_mode_supported(self, stage_config: Any) -> None:
        """Refuse a ``localized_only`` ADetailer stage on a backend that cannot run it (never a whole-image fallback)."""

        config = dict(stage_config or {}) if isinstance(stage_config, Mapping) else {}
        extra = config.get("extra")
        if isinstance(extra, Mapping):
            config.update(extra)
        try:
            mode = execution_mode(config)
        except LocalizedRefinementError as exc:
            raise ValueError(f"ADetailer stage refused: {exc}") from exc
        if mode == LOCALIZED_ONLY and not self.capabilities.supports_localized_adetailer:
            raise ValueError(
                f"The '{self.backend_id}' image backend cannot run localized-only ADetailer refinement "
                "(it needs the StableNew companion extension of the managed Forge runtime). The job is refused; "
                "StableNew never falls back to re-generating the whole image."
            )

    def _validate_request(self, request: ImageExecutionRequest) -> None:
        """Pure intent check, run before any runtime side effect (raise to refuse)."""

        self._reject_foreign_model_profile(request.backend_options)
        if request.stage_name == "adetailer":
            self._require_adetailer_mode_supported(request.stage_config)
        validate_frozen_mask_target(
            request.selected_model or "",
            {"image": {"backend_id": self.backend_id}},
            request.stage_config,
            [request.stage_name],
        )
        if request.stage_name == "txt2img":
            from src.image_backends.forge_controlnet_units import validate_intent

            validate_intent(
                request.execution_config, (request.stage_name,), backend_id=self.backend_id
            )
            validate_openpose_intent(
                request.execution_config,
                (request.stage_name,),
                backend_id=self.backend_id,
                backend_supported=self.capabilities.supports_openpose_conditioning,
            )

    def _before_dispatch(self, pipeline: Any, request: ImageExecutionRequest) -> None:
        """Last check before the first generation POST of this stage (raise to refuse)."""

    def _finalize_config(
        self, request: ImageExecutionRequest, config: dict[str, Any]
    ) -> dict[str, Any]:
        """Backend-specific projection of the finished executor config (identity by default)."""

        return config

    @staticmethod
    def _warn_identity_reprobe(pipeline: Any, request: ImageExecutionRequest, message: str) -> None:
        """Log a re-probe against the job and show it on the job's status line (best effort)."""

        logger.warning("[identity] job=%s stage=%s %s", request.job_id, request.stage_name, message)
        emit = getattr(pipeline, "_emit_status_update", None)
        if not callable(emit) or not request.job_id:
            return
        try:
            emit(
                {
                    "job_id": request.job_id,
                    "current_stage": request.stage_name,
                    "stage_detail": f"Warning: {message}",
                }
            )
        except Exception:  # noqa: BLE001 - observability must never stop the job
            logger.debug(
                "Could not show the identity re-probe warning on the status line", exc_info=True
            )

    def execute(self, pipeline: Any, request: ImageExecutionRequest) -> ImageExecutionResult | None:
        if request.stage_name in ("txt2img", "img2img"):
            self._enforce_sdxl_loras(request.prompt, request.selected_model)
        self._validate_request(request)
        trace = getattr(pipeline, "_image_performance", None)
        # Release conflicting StableNew-owned runtime residency (owned Comfy, the other WebUI
        # identity, cached SVD state) before this backend is used; never touches an external
        # runtime.  See PR-RUNTIME-100 / PR-IMG-FORGE-100.
        with timed_step(trace, "runtime_transition"):
            transition = self._transition.prepare_for(self.transition_target)
        if not transition.ready:
            raise RuntimeTransitionError(transition)
        # Read-only identity guard: reject a backend/endpoint mismatch before any generation POST.
        self.last_identity_decision = None
        with timed_step(trace, "runtime_identity"):
            verify_backend_runtime_identity(
                self.backend_id,
                getattr(pipeline, "client", None),
                self._identity_attestor,
                record=lambda decision: setattr(self, "last_identity_decision", decision),
                warn=lambda message: self._warn_identity_reprobe(pipeline, request, message),
            )
        decision = self.last_identity_decision
        reprobes: list[str] = list(decision.reprobes) if decision is not None else []
        with timed_step(trace, "before_dispatch"):
            self._before_dispatch(pipeline, request)

        if request.stage_name == "txt2img":
            config = self._finalize_config(request, self._txt2img_executor_config(request))
            result = pipeline.run_txt2img_stage(
                request.prompt,
                request.negative_prompt,
                config,
                request.output_dir,
                image_name=str(request.image_name or "txt2img"),
                cancel_token=request.cancel_token,
                learning_sample_names=request.learning_sample_names,
            )
        elif request.stage_name == "img2img":
            if request.input_image_path is None:
                raise ValueError("img2img requires input image from previous stage")
            config = self._finalize_config(request, self._stage_executor_config(request))
            result = pipeline.run_img2img_stage(
                input_image_path=request.input_image_path,
                prompt=request.prompt,
                config=config,
                output_dir=request.output_dir,
                image_name=str(request.image_name or "img2img"),
                cancel_token=request.cancel_token,
            )
        elif request.stage_name == "adetailer":
            if request.input_image_path is None:
                raise ValueError("adetailer requires input image from previous stage")
            config = self._stage_executor_config(request)
            extra_prompt = config.pop("prompt", None)
            extra_negative = config.pop("negative_prompt", None)
            if extra_prompt is not None:
                config["adetailer_prompt"] = extra_prompt
            if extra_negative is not None:
                config["adetailer_negative_prompt"] = extra_negative
            config["adetailer_enabled"] = True
            result = pipeline.run_adetailer_stage(
                input_image_path=request.input_image_path,
                config=config,
                output_dir=request.output_dir,
                image_name=str(request.image_name or "adetailer"),
                prompt=request.prompt,
                negative_prompt=request.negative_prompt,
                cancel_token=request.cancel_token,
            )
        elif request.stage_name == "upscale":
            if request.input_image_path is None:
                raise ValueError("upscale requires input image from previous stage")
            config = self._stage_executor_config(request)
            config.setdefault("prompt", request.prompt)
            config.setdefault("negative_prompt", request.negative_prompt)
            result = pipeline.run_upscale_stage(
                input_image_path=request.input_image_path,
                config=config,
                output_dir=request.output_dir,
                image_name=str(request.image_name or "upscale"),
                cancel_token=request.cancel_token,
            )
        else:
            raise ValueError(
                f"{self.backend_id} image backend does not support stage '{request.stage_name}'"
            )
        if not isinstance(result, dict):
            return None
        metadata: dict[str, Any] = {
            "backend_id": self.backend_id,
            "executor": f"pipeline.run_{request.stage_name}_stage",
        }
        if reprobes:
            metadata["identity_reprobes"] = reprobes
        return ImageExecutionResult.from_stage_result(
            backend_id=self.backend_id,
            stage_name=request.stage_name,
            result=result,
            backend_metadata=metadata,
        )
