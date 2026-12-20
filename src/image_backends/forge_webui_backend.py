"""Forge WebUI image backend (PR-IMG-FORGE-100): the ``forge_webui`` identity, the new-work default (PR-IMG-FORGE-120).

Forge shares StableNew's WebUI-family executor with A1111; the stage translation is inherited from
``WebUIFamilyImageBackend`` unchanged. What makes this a distinct backend is its durable identity,
the ``forge_webui`` runtime-transition target (A1111 and Forge occupy one WebUI-family slot, so the
other identity is released only when StableNew owns it), and the read-only runtime identity guard
that requires a *positively identified* Forge endpoint before any generation dispatch. It never
falls back to A1111 and is never selected for historical records without an image backend (those resolve
to A1111, ``LEGACY_MISSING_IMAGE_BACKEND_ID``); only newly constructed work defaults to it.

Capabilities are exactly the four still-image stages StableNew's executor already drives. ControlNet
is deliberately not a StableNew image stage. The one bounded exception is conditioning, not a stage
(PR-IMG-CNET-210): a frozen PromptPack OpenPose unit on the *base txt2img request*, admitted read-only against
the running Forge's own ControlNet extension before dispatch (``forge_controlnet``) and refused, never
dropped, anywhere else.

Model-specific Forge translation lives here (PR-IMG-116): when ``backend_options.image.model_profile``
names the qualified FLUX.2 Klein 4B FP8 profile, the backend validates the immutable intent against the
profile (rejecting conflicts instead of rewriting them), gates dispatch on host memory, projects the
profile's exact checkpoint/module set and fixed sampling parameters onto the executor config, and
records durable evidence. Work without a model profile (SDXL, ...) takes the inherited stage path, preceded by a module-baseline
check (PR-IMG-FORGE-D110): Forge persists ``forge_additional_modules`` across jobs, so a previous Klein
job's text encoder/VAE would otherwise be applied to an ordinary checkpoint. Every such stage reads the
endpoint's module selection and, only when it is a non-empty selection that differs from what the work
needs (nothing for Automatic VAE, exactly the requested VAE otherwise), writes and verifies the needed set
through the existing ``ForgeWebUIClient`` module API before the stage can load a model. Unreadable or
unverifiable state refuses the stage; nothing depends on a previous job's cleanup.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any

from src.api.forge_client import ForgeVAEError, module_set_key
from src.api.webui_identity_attestation import ManagedWebUIIdentityAttestor
from src.assets.component_evidence import ComponentEvidence, inspect_component_file
from src.conditioning.openpose import SLOT_FIELD as OPENPOSE_FIELD
from src.conditioning.openpose_snapshot import FrozenOpenPose, verify_frozen
from src.image_backends.exact_model_profile import (
    ForgeExactModelProfile,
    resolve_model_profile,
    validate_profile_intent,
)
from src.image_backends.forge_controlnet import (
    CODE_BACKEND,
    RUNTIME_KEY,
    ControlNetCatalog,
    OpenPoseAdmission,
    OpenPoseDispatchError,
    admit_openpose,
    validate_openpose_intent,
)
from src.image_backends.forge_controlnet import declared as openpose_declared
from src.image_backends.forge_controlnet_units import (
    RUNTIME_KEY as UNITS_RUNTIME_KEY,
)
from src.image_backends.forge_controlnet_units import (
    UnitsAdmission,
    admit_units,
)
from src.image_backends.forge_controlnet_units import (
    validate_intent as validate_units_intent,
)
from src.image_backends.forge_controlnet_units import (
    validate_target as validate_units_target,
)
from src.image_backends.forge_flux1_profile import (
    FIXED_CLIP_SKIP as FLUX1_CLIP_SKIP,
)
from src.image_backends.forge_flux1_profile import (
    FLUX1_PROVENANCE_KEY,
    Flux1Profile,
    distilled_cfg_conflicts,
    flux1_provenance,
)
from src.image_backends.forge_klein_assets import (
    _active_manager,
    await_listed_catalogs,
    verify_flux1_assets,
    verify_klein_assets,
    verify_zimage_assets,
    verify_zimage_loras,
)
from src.image_backends.forge_klein_lora import (
    FLUX1_RULE,
    KLEIN_4B_RULE,
    ZIMAGE_TURBO_RULE,
    KleinLoraDecision,
    LoraResolver,
    LoraTag,
    RegistryLoraResolver,
    evaluate_klein_loras,
    frozen_selection_problems,
    lora_fit_problems,
    observe_lora_consumption,
)
from src.image_backends.forge_klein_profile import (
    EDIT_STAGE_CHAIN,
    KLEIN_EDIT_METADATA_KEY,
    MODE_SINGLE_REFERENCE_EDIT,
    KleinProfile,
    KleinProfileError,
    detect_unsupported_features,
    is_klein_transformer_name,
    klein_provenance,
)
from src.image_backends.forge_klein_readiness import (
    HostMemorySnapshot,
    KleinReadiness,
    check_klein_host_memory,
    read_host_memory,
)
from src.image_backends.forge_module_choice import ModuleChoice, choose_modules
from src.image_backends.forge_zimage_profile import (
    ZImageProfile,
    ZImageProfileError,
    is_zimage_transformer_name,
    split_zimage_loras,
    validate_zimage_adetailer,
    validate_zimage_config,
    validate_zimage_img2img,
    validate_zimage_njr,
    validate_zimage_upscale,
    verify_zimage_dispatch_state,
    zimage_chain_allowed,
    zimage_lora_decisions,
    zimage_size_allowed,
)
from src.image_backends.image_backend_types import (
    FORGE_IMAGE_BACKEND_ID,
    ImageBackendCapabilities,
    ImageExecutionRequest,
    ImageExecutionResult,
    resolve_image_backend_id,
)
from src.image_backends.model_policy_warnings import unqualified_model_warning
from src.image_backends.model_readiness import ModelReadiness
from src.image_backends.model_readiness_probe import probe_model_readiness
from src.image_backends.webui_family_backend import WebUIFamilyImageBackend
from src.pipeline.image_performance import ImagePerformanceTrace
from src.pipeline.policy_warnings import PolicyWarning, is_accepted
from src.services.runtime_transition_service import (
    RUNTIME_FORGE_WEBUI,
    RuntimeTransitionCoordinator,
)
from src.utils.memory_warnings import append_memory_warning
from src.utils.webui_resource_names import normalize_vae_config_value

logger = logging.getLogger(__name__)

_AUTOMATIC_VAE = frozenset({"", "automatic", "none"})
SD_MODULES_ENDPOINT = "/sdapi/v1/sd-modules"


def _name_key(name: str) -> str:
    base = name.replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    return base.rsplit(".", 1)[0] if "." in base else base


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class ForgeUnsupportedIntentError(ValueError):
    """The job asks for something the Forge runtime cannot do; refused before any dispatch."""


class ForgeUnqualifiedModelError(ForgeUnsupportedIntentError):
    """A positively identified multi-component checkpoint without a qualified profile (PR-IMG-MODELS-150).

    Raised before any module write or generation POST. ``readiness`` carries the path-free evidence record.
    """

    def __init__(self, readiness: ModelReadiness) -> None:
        self.readiness = readiness
        super().__init__(
            f"{readiness.summary()} Generation was not dispatched and the Forge module selection was not changed."
        )


def _zimage_lora_selection(
    profile: ZImageProfile, prompt: str, resolver: Callable[[], LoraResolver]
) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
    """The Z-Image LoRAs of a prompt and why any is refused, in the evidence shape every profile LoRA uses.

    ``resolver`` is only called for a name outside the profile's pins, so a pinned-only job never reads the registry.
    """

    if not profile.max_loras:
        return [], (), ()
    tags = split_zimage_loras(prompt)[0]
    pins = {asset.logical_name for asset in profile.loras}
    needs_evidence = profile.admits_named_loras and any(tag.name not in pins for tag in tags)
    decisions = zimage_lora_decisions(profile, tags, resolver() if needs_evidence else None)
    return lora_fit_problems(decisions, ZIMAGE_TURBO_RULE), decisions, tags


def _selection_from_config(config: Mapping[str, Any]) -> Any:
    metadata = config.get("metadata")
    return metadata.get("klein_lora_selection") if isinstance(metadata, Mapping) else None


_HYPERNETWORK_SECTIONS = (
    "txt2img",
    "img2img",
    "adetailer",
    "upscale",
)  # the image stages, as config sections and stage types


def requested_hypernetworks(config: Mapping[str, Any] | None) -> list[str]:
    """Hypernetworks a run config asks for: a stage or top-level ``hypernetwork`` that is not none, or a sweep entry."""

    data = config if isinstance(config, Mapping) else {}

    def active(value: Any) -> str:
        text = str(value or "").strip()
        return "" if text.lower() in {"", "none"} else text

    found: list[str] = []
    if active(data.get("hypernetwork")):
        found.append(active(data.get("hypernetwork")))
    for section in _HYPERNETWORK_SECTIONS:
        stage = data.get(section)
        if isinstance(stage, Mapping) and active(stage.get("hypernetwork")):
            found.append(f"{active(stage.get('hypernetwork'))} ({section})")
    pipeline = data.get("pipeline")
    for entry in (pipeline.get("hypernetworks") if isinstance(pipeline, Mapping) else None) or []:
        name = entry.get("name") if isinstance(entry, Mapping) else entry
        if active(name):
            found.append(f"{active(name)} (randomizer sweep)")
    return found


def requested_hypernetworks_for_njr(njr: Any) -> list[str]:
    """Hypernetwork intent anywhere the immutable NJR can execute it.

    ``PipelineRunner`` serializes each ``StageConfig`` and the executor config flattens its ``extra``, so an enabled image
    stage's ``extra`` is read exactly like the run config (``requested_hypernetworks`` is the single rule for both).
    """

    found = requested_hypernetworks(getattr(njr, "config", None))
    for stage in getattr(njr, "stage_chain", None) or ():
        stage_type = str(getattr(stage, "stage_type", "") or "")
        if not getattr(stage, "enabled", False) or stage_type not in _HYPERNETWORK_SECTIONS:
            continue  # a disabled stage is never dispatched; non-image stages are not this backend's
        found.extend(
            f"{item} ({stage_type} stage extra)"
            for item in requested_hypernetworks(getattr(stage, "extra", None))
        )
    return found


class ForgeWebUIImageBackend(WebUIFamilyImageBackend):
    backend_id = FORGE_IMAGE_BACKEND_ID
    capabilities = ImageBackendCapabilities(
        backend_id=backend_id,
        stage_types=("txt2img", "img2img", "adetailer", "upscale"),
        supports_hypernetworks=False,  # the pinned Forge Neo removed Hypernetworks
        supports_openpose_conditioning=True,  # built-in ControlNet extension; one pre-rendered unit, base txt2img only
        supports_localized_adetailer=True,  # the managed runtime's stablenew-adetailer-local companion extension
    )
    transition_target = RUNTIME_FORGE_WEBUI

    def __init__(
        self,
        *,
        transition: RuntimeTransitionCoordinator | None = None,
        memory_probe: Callable[[], HostMemorySnapshot] | None = None,
        lora_resolver: LoraResolver | None = None,
        identity_attestor: ManagedWebUIIdentityAttestor | None = None,
        controlnet_root: Path | str | None = None,
        identity_forge_data_dir: Path | str | None = None,
    ) -> None:
        super().__init__(transition=transition, identity_attestor=identity_attestor)
        self._identity_forge_data_dir = (
            identity_forge_data_dir  # a seam: otherwise the owned Forge's --data-dir
        )
        self._memory_probe = memory_probe
        self._controlnet_root_override = controlnet_root
        self._openpose: dict[str | None, OpenPoseAdmission] = {}
        self._controlnet_units: dict[str | None, UnitsAdmission] = {}
        self._lora_resolver = lora_resolver
        self._lora_evidence: dict[
            str | None, tuple[tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]
        ] = {}
        self._readiness: dict[str | None, KleinReadiness] = {}
        self._identity: dict[str | None, dict[str, Any]] = {}
        self._verified_source: dict[str | None, dict[str, Any]] = {}
        self._module_baseline: dict[str | None, dict[str, Any]] = {}
        self._policy_warnings: dict[str | None, dict[str, Any]] = {}
        #: Modules an unqualified multi-component checkpoint runs with (MODEL-FIX), per job; absent when none is chosen.
        self._module_choice: dict[str | None, ModuleChoice] = {}
        #: (path, size, mtime_ns) -> header evidence; a replaced file is re-read, an unchanged one is not.
        self._component_cache: dict[tuple[str, int, int], ComponentEvidence] = {}

    # ------------------------------------------------------------------ profile validation

    @staticmethod
    def _profile_for(backend_options: Any) -> ForgeExactModelProfile | None:
        profile = resolve_model_profile(backend_options)
        if profile is None or isinstance(profile, (KleinProfile, ZImageProfile, Flux1Profile)):
            return profile
        # Unreachable through admission (the foreign-profile guard runs first); fail closed regardless.
        raise KleinProfileError(
            f"{profile.display_name} requires the '{profile.backend_id}' backend; StableNew never switches or falls "
            "back between backends."
        )

    @staticmethod
    def _vae_conflict(vae: Any, profile: ForgeExactModelProfile) -> list[str]:
        name = str(vae or "").strip()
        if name.lower() in _AUTOMATIC_VAE:
            return []
        if name.lower().rsplit(".", 1)[0] == profile.vae.logical_name.lower():
            return []
        return [f"VAE '{name}' (the profile fixes {profile.vae.filename})"]

    @staticmethod
    def _global_term_conflicts(config: Mapping[str, Any]) -> list[str]:
        found: list[str] = []
        for key, label in (
            ("global_positive_prompt", "global positive prompt terms"),
            ("global_negative_prompt", "global negative prompt terms"),
        ):
            if str(config.get(key) or "").strip():
                found.append(label)
        return found

    def _resolver(self) -> LoraResolver:
        if self._lora_resolver is None:
            self._lora_resolver = RegistryLoraResolver()
        return self._lora_resolver

    def _lora_conflicts(
        self,
        profile: ForgeExactModelProfile,
        *,
        stage_names: Any,
        prompt: str,
        config: Mapping[str, Any],
        declared: Any = (),
    ) -> tuple[list[str], tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]]:
        """Profile v2 only: the one-compatible-LoRA contract (v1 rejects every LoRA via the feature list)."""

        if profile.max_loras <= 0:
            return [], (), ()
        problems, decisions, tags = evaluate_klein_loras(
            max_loras=profile.max_loras,
            prompt=prompt,
            declared=tuple((str(tag.name), float(tag.weight)) for tag in declared or ()),
            lora_strength_overrides=bool(config.get("lora_strengths")),
            resolver=self._resolver(),
            rule=FLUX1_RULE if isinstance(profile, Flux1Profile) else KLEIN_4B_RULE,
        )
        if tags and tuple(str(stage) for stage in stage_names) == EDIT_STAGE_CHAIN:
            problems.append(
                "a LoRA with a single-reference edit is not qualified (text-to-image only)"
            )
        return problems, decisions, tags

    def validate_njr_intent(self, njr: Any, stage_names: list[str]) -> None:
        backend_options = getattr(njr, "backend_options", None) or {}
        config = getattr(njr, "config", None) or {}
        config = config if isinstance(config, Mapping) else {}
        self._validate_openpose_njr(njr, backend_options, config, stage_names)
        units = validate_units_intent(config, stage_names, backend_id=self.backend_id)
        if units is not None:
            validate_units_target(
                str(getattr(njr, "base_model", "") or ""),
                self.backend_id,
                backend_options,
                tuple(unit.modality for unit in units.units),
            )
        hypernetworks = requested_hypernetworks_for_njr(njr)
        if hypernetworks and not self.capabilities.supports_hypernetworks:
            raise ForgeUnsupportedIntentError(
                "Hypernetworks are not supported by the Forge runtime (the pinned Forge Neo removed them), but this job "
                f"requests: {', '.join(hypernetworks)}. Generation was not dispatched. Remove the hypernetwork, or "
                "select the A1111 compatibility runtime (webui_runtime_identity = a1111_webui) to use it."
            )
        # NJR.extra_metadata is the canonical JSON projection of frozen provenance.
        selection = getattr(njr, "extra_metadata", {}).get("klein_lora_selection")
        profile = self._profile_for(backend_options)
        if isinstance(profile, ZImageProfile) or is_zimage_transformer_name(
            getattr(njr, "base_model", None)
        ):
            validate_zimage_njr(njr, stage_names)
            if isinstance(profile, ZImageProfile):
                refused = _zimage_lora_selection(
                    profile, str(njr.positive_prompt or ""), self._resolver
                )[0]
                if refused:
                    raise ZImageProfileError("; ".join(refused))
            return
        if profile is None:
            if selection is not None or _selection_from_config(config) is not None:
                raise ForgeUnsupportedIntentError(
                    "Frozen Klein selection requires an exact execution profile; rebuild Preview"
                )
            return
        lora_problems, _decisions, _tags = self._lora_conflicts(
            profile,
            stage_names=stage_names,
            prompt=str(njr.positive_prompt or ""),
            config=config,
            declared=getattr(njr, "lora_tags", ()),
        )
        if selection != _selection_from_config(config):
            lora_problems.append(
                "frozen Klein selection config/provenance differs; rebuild Preview"
            )
        lora_problems.extend(
            frozen_selection_problems(
                selection,
                dict(backend_options.get("image", {}).get("model_profile") or {}),
                _decisions,
                _tags,
            )
        )
        features = (
            detect_unsupported_features(
                config,
                positive_prompt=str(njr.positive_prompt or ""),
                lora_admitted=profile.max_loras > 0,
            )
            + self._vae_conflict(getattr(njr, "vae", None), profile)
            + self._global_term_conflicts(config)
            + lora_problems
            + (
                distilled_cfg_conflicts(config, profile)
                if isinstance(profile, Flux1Profile)
                else []
            )
        )
        input_images = tuple(getattr(njr, "input_image_paths", ()) or ())
        mode = validate_profile_intent(
            profile,
            backend_id=resolve_image_backend_id(backend_options),
            stage_names=stage_names,
            model_name=str(getattr(njr, "base_model", "") or ""),
            sampler=getattr(njr, "sampler_name", None),
            scheduler=getattr(njr, "scheduler", None),
            steps=getattr(njr, "steps", None),
            cfg_scale=getattr(njr, "cfg_scale", None),
            width=getattr(njr, "width", None),
            height=getattr(njr, "height", None),
            negative_prompt=getattr(njr, "negative_prompt", None),
            unsupported_features=features,
        )
        expected_inputs = 1 if mode == MODE_SINGLE_REFERENCE_EDIT else 0
        if len(input_images) != expected_inputs:
            raise KleinProfileError(
                f"{profile.display_name} {mode} needs exactly {expected_inputs} source image(s); "
                f"this job has {len(input_images)} (multi-reference is not supported)."
            )

    def _validate_request(self, request: ImageExecutionRequest) -> None:
        if request.stage_name == "txt2img":
            self._validate_openpose_request(request)
        profile = self._profile_for(request.backend_options)
        if profile is None and is_zimage_transformer_name(request.selected_model):
            raise ZImageProfileError(
                "Z-Image requires its immutable execution profile; no generic fallback"
            )
        if isinstance(profile, ZImageProfile) and request.stage_name == "adetailer":
            self._validate_zimage_adetailer_request(profile, request)
        elif isinstance(profile, ZImageProfile) and request.stage_name == "img2img":
            self._validate_zimage_img2img_request(profile, request)
        elif isinstance(profile, ZImageProfile) and request.stage_name == "upscale":
            # Forge's extras upscale never runs the checkpoint, so the sampling-recipe checks below do not apply to it.
            self._validate_zimage_upscale_request(profile, request)
            return
        elif isinstance(profile, ZImageProfile):
            validate_zimage_config(
                request.execution_config,
                prompt=request.prompt,
                negative=request.negative_prompt,
                adetailer="adetailer" in profile.modes,
                upscale="upscale" in profile.modes,
                profile=profile,
            )
            stage = dict(request.stage_config or {})
            extra = stage.pop("extra", {})
            validate_zimage_config(
                extra if isinstance(extra, Mapping) else {}, prompt=request.prompt, profile=profile
            )
            validate_zimage_config(stage, prompt=request.prompt, profile=profile)
            validate_zimage_config(
                {
                    "seed": request.seed,
                    "images_per_prompt": request.image_count,
                    "vae": request.selected_vae,
                },
                profile=profile,
            )
            if not request.prompt.strip() or request.input_image_path is not None:
                raise ZImageProfileError(
                    "Z-Image requires positive txt2img intent with no input image"
                )
        if profile is None:
            if _selection_from_config(request.execution_config) is not None:
                raise ForgeUnsupportedIntentError(
                    "Frozen Klein selection requires an exact execution profile; rebuild Preview"
                )
            return
        if isinstance(profile, ZImageProfile):
            # validate_zimage_config above judged the tags; the served bytes are verified before dispatch.
            lora_problems, decisions, tags = _zimage_lora_selection(
                profile, request.prompt, self._resolver
            )
        else:
            lora_problems, decisions, tags = self._lora_conflicts(
                profile,
                stage_names=(request.stage_name,),
                prompt=request.prompt,
                config=request.execution_config,
            )
        lora_problems.extend(
            frozen_selection_problems(
                _selection_from_config(request.execution_config),
                dict(request.backend_options.get("image", {}).get("model_profile") or {}),
                decisions,
                tags,
            )
        )
        features = (
            detect_unsupported_features(
                request.execution_config,
                positive_prompt=request.prompt,
                lora_admitted=profile.max_loras > 0,
            )
            + self._vae_conflict(request.selected_vae, profile)
            + self._global_term_conflicts(request.execution_config)
            + lora_problems
            + (
                distilled_cfg_conflicts(request.execution_config, profile)
                if isinstance(profile, Flux1Profile)
                else []
            )
        )
        if isinstance(profile, Flux1Profile) and request.input_image_path is not None:
            features.append("an input image (txt2img only)")
        if int(request.image_count or 1) != 1:
            features.append(f"image count {request.image_count}")
        # Z-Image admits ADetailer after this job's own txt2img, or alone on one picture (a re-work), and from FP8 v5 /
        # full precision v3 img2img on one picture, so those stages are judged with the job's chain; a chain that does
        # not name the stage is not a Z-Image mode.
        stage_names: tuple[str, ...] = (request.stage_name,)
        if isinstance(profile, ZImageProfile) and request.stage_name in ("adetailer", "img2img"):
            if request.stage_name not in request.stage_chain:
                raise ZImageProfileError(
                    "Z-Image supports only Forge txt2img, with ADetailer after it from v2 "
                    "(or ADetailer alone on one picture) and img2img on one picture from FP8 v5 or full precision v3; "
                    f"this job's chain does not include its {request.stage_name} stage"
                )
            stage_names = request.stage_chain
        validate_profile_intent(
            profile,
            backend_id=request.backend_id,
            stage_names=stage_names,
            model_name=request.selected_model or "",
            sampler=request.sampler,
            scheduler=request.scheduler,
            steps=request.steps,
            cfg_scale=request.cfg_scale,
            width=request.width,
            height=request.height,
            negative_prompt=request.negative_prompt,
            unsupported_features=features,
        )
        if tags:
            self._lora_evidence[request.job_id] = (decisions, tags)

    # ------------------------------------------------------------------ served-LoRA binding (PR-IMG-117)

    def _assert_lora_served(
        self, pipeline: Any, request: ImageExecutionRequest, only: tuple[LoraTag, ...] | None = None
    ) -> dict[str, Any]:
        """Forge itself must list the admitted adapter, and serve the file the registry identified.

        Read-only. The registry's SHA-256 identity is the only byte authority; this binds it to the file the
        serving Forge reports (a same-named different file is refused), without a second hashing authority.
        """

        tags = only if only is not None else self._lora_evidence.get(request.job_id, ((), ()))[1]
        client = getattr(pipeline, "client", None)
        lister = getattr(client, "get_loras", None)
        if not callable(lister):
            raise KleinProfileError(
                "This Forge client cannot list LoRAs; refusing to dispatch a LoRA job without confirming "
                "Forge serves the adapter."
            )
        listed = lister()
        if not isinstance(listed, list):
            raise KleinProfileError(
                "Forge's LoRA listing could not be read; refusing to dispatch a LoRA job."
            )
        locator = getattr(self._resolver(), "locations_for", None)
        served: dict[str, Any] = {}
        for tag in tags:
            key = tag.name.strip().lower()
            entry = next(
                (
                    item
                    for item in listed
                    if key
                    in {str(item.get("name") or "").lower(), str(item.get("alias") or "").lower()}
                ),
                None,
            )
            if entry is None:
                raise KleinProfileError(
                    f"Forge does not list the LoRA '{tag.name}'. Place the file where the managed Forge reads "
                    "LoRAs (and restart or refresh Forge) before submitting."
                )
            forge_path = str(entry.get("path") or "")
            bound = None
            if forge_path and callable(locator):
                wanted = {os.path.normcase(os.path.realpath(p)) for p in locator(tag.name)}
                bound = os.path.normcase(os.path.realpath(forge_path)) in wanted
                if not bound:
                    raise KleinProfileError(
                        f"Forge serves the LoRA '{tag.name}' from a different file than StableNew's local asset "
                        "identity (same name, different path); refusing to dispatch."
                    )
            served[tag.name] = {"listed": True, "path_bound_to_registry_identity": bound}
        return served

    @staticmethod
    def _lora_log_observation(tag: LoraTag) -> dict[str, Any]:
        """Forge's own log line for applying the adapter, via the existing manager's output tail (never raises)."""

        try:
            manager = _active_manager()
            tail = manager.get_recent_output_tail(max_lines=400) if manager is not None else {}
            lines = (
                str(tail.get("stdout_tail") or "").splitlines()
                + str(tail.get("stderr_tail") or "").splitlines()
            )
            return observe_lora_consumption(lines, tag.name)
        except Exception:
            logger.debug("Could not read Forge's LoRA log lines", exc_info=True)
            return {"consumed": None, "source": "unavailable"}

    # ------------------------------------------------------------------ OpenPose conditioning (PR-IMG-CNET-210)

    def _validate_openpose_njr(
        self, njr: Any, backend_options: Any, config: Mapping[str, Any], stage_names: list[str]
    ) -> None:
        """Pure intent check: conditioning must be exactly the frozen record, on a txt2img stage, for an ordinary model."""

        frozen = validate_openpose_intent(
            config, stage_names, backend_id=self.backend_id, backend_supported=True
        )
        if frozen is None:
            return
        model_name = getattr(njr, "base_model", None)
        if (
            self._profile_for(backend_options) is not None
            or is_klein_transformer_name(model_name)
            or is_zimage_transformer_name(model_name)
        ):
            raise OpenPoseDispatchError(
                CODE_BACKEND,
                "This exact-profile model does not support ControlNet conditioning, so the job was not dispatched. "
                "Select an SDXL checkpoint or remove the OpenPose conditioning.",
            )

    def _validate_openpose_request(self, request: ImageExecutionRequest) -> None:
        units = (
            validate_units_intent(
                request.execution_config, (request.stage_name,), backend_id=self.backend_id
            )
            if request.stage_name == "txt2img"
            else None
        )
        if units is not None:
            if request.input_image_path is not None:
                raise OpenPoseDispatchError(
                    CODE_BACKEND, "ControlNet applies to base txt2img, not image edits."
                )
            validate_units_target(
                request.selected_model or "",
                self.backend_id,
                request.backend_options,
                tuple(unit.modality for unit in units.units),
            )
        frozen = validate_openpose_intent(
            request.execution_config,
            (request.stage_name,),
            backend_id=self.backend_id,
            backend_supported=True,
        )
        if frozen is None:
            return
        if request.input_image_path is not None:
            raise OpenPoseDispatchError(
                CODE_BACKEND,
                "OpenPose conditioning applies to initial txt2img generation, not to image edits.",
            )
        if (
            self._profile_for(request.backend_options) is not None
            or is_klein_transformer_name(request.selected_model)
            or is_zimage_transformer_name(request.selected_model)
        ):
            raise OpenPoseDispatchError(
                CODE_BACKEND,
                "This exact-profile model does not support ControlNet conditioning, so the job was not dispatched.",
            )

    @staticmethod
    def _validate_zimage_adetailer_request(
        profile: ZImageProfile, request: ImageExecutionRequest
    ) -> None:
        """v2: ADetailer on the picture this job's txt2img just made, under the sampling lock."""

        if "adetailer" not in profile.modes:
            raise ZImageProfileError("Z-Image v1 has no ADetailer stage")
        validate_zimage_config(
            request.execution_config,
            prompt=request.prompt,
            negative=request.negative_prompt,
            adetailer=True,
            upscale="upscale" in profile.modes,
            profile=profile,
        )
        stage = dict(request.stage_config or {})
        extra = stage.pop("extra", {})
        validate_zimage_adetailer(
            {**stage, **(extra if isinstance(extra, Mapping) else {})}, profile
        )
        if request.input_image_path is None:
            raise ZImageProfileError("Z-Image ADetailer needs the picture txt2img made")

    @staticmethod
    def _validate_zimage_img2img_request(
        profile: ZImageProfile, request: ImageExecutionRequest
    ) -> None:
        """FP8 v5 / full precision v3: img2img on the one existing picture of a re-work, under the sampling lock."""

        if "img2img" not in profile.modes:
            raise ZImageProfileError(
                f"{profile.display_name} has no img2img mode (FP8 v5 and full precision v3 admit it)"
            )
        validate_zimage_config(
            request.execution_config,
            prompt=request.prompt,
            negative=request.negative_prompt,
            adetailer="adetailer" in profile.modes,
            upscale="upscale" in profile.modes,
            profile=profile,
            img2img=True,
        )
        stage = dict(request.stage_config or {})
        extra = stage.pop("extra", {})
        validate_zimage_img2img(
            {**stage, **(extra if isinstance(extra, Mapping) else {})}, None, profile
        )
        validate_zimage_config(
            {
                "seed": request.seed,
                "images_per_prompt": request.image_count,
                "vae": request.selected_vae,
            },
            profile=profile,
        )
        if not request.prompt.strip() or request.input_image_path is None:
            raise ZImageProfileError(
                "Z-Image img2img needs a positive prompt and the one picture it re-works"
            )

    @staticmethod
    def _validate_zimage_upscale_request(
        profile: ZImageProfile, request: ImageExecutionRequest
    ) -> None:
        """FP8 v6 / full precision v4: the upscaler-model upscale, the last stage of the job's chain.

        It runs Forge's extras upscale on the picture the job holds at that point and never the checkpoint, so it has no
        sampler, steps, CFG or shift to judge; the stage's own settings are the single mode and an upscaler model
        (``validate_zimage_upscale``). Hires fix and diffusion upscale are refused there with their reasons.
        """

        if "upscale" not in profile.modes:
            raise ZImageProfileError(
                f"{profile.display_name} has no upscale mode (FP8 v6 and full precision v4 admit it)"
            )
        chain = tuple(request.stage_chain)
        if chain[-1:] != ("upscale",) or not zimage_chain_allowed(profile, chain):
            raise ZImageProfileError(
                "Z-Image supports the upscaler-model upscale only as the last stage of a chain it admits "
                f"(or alone on one existing picture); this job's chain is {list(chain)}"
            )
        validate_zimage_config(
            request.execution_config,
            prompt=request.prompt,
            negative=request.negative_prompt,
            adetailer="adetailer" in profile.modes,
            upscale=True,
            profile=profile,
            img2img="img2img" in chain,
        )
        stage = dict(request.stage_config or {})
        extra = stage.pop("extra", {})
        validate_zimage_upscale({**stage, **(extra if isinstance(extra, Mapping) else {})}, profile)
        validate_zimage_config(
            {
                "seed": request.seed,
                "images_per_prompt": request.image_count,
                "vae": request.selected_vae,
            },
            profile=profile,
        )
        if request.input_image_path is None:
            raise ZImageProfileError("Z-Image upscale needs the picture it enlarges")

    def _controlnet_root(self) -> Path | None:
        if self._controlnet_root_override is not None:
            return Path(self._controlnet_root_override)
        webui_root = self._webui_root()
        return None if webui_root is None else webui_root / "models" / "ControlNet"

    @staticmethod
    def _webui_root() -> Path | None:
        try:
            from src.assets import AssetRegistry

            webui_root = AssetRegistry().webui_root
        except Exception:  # noqa: BLE001 - an unreadable configuration only means "unverified", never a crash
            return None
        return None if webui_root is None else Path(webui_root)

    def _admit_openpose(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> OpenPoseAdmission | UnitsAdmission:
        """Read-only admission against the running Forge (the executor re-verifies the bytes at the wire)."""

        multi = validate_units_intent(
            request.execution_config, (request.stage_name,), backend_id=self.backend_id
        )
        frozen = (
            None
            if multi is not None
            else FrozenOpenPose.from_config(request.execution_config.get(OPENPOSE_FIELD))
        )
        for image in [unit.image for unit in multi.units] if multi is not None else [frozen]:
            assert image is not None
            verify_frozen(
                image
            )  # missing/changed snapshot: refuse before anything is selected or written
        client = getattr(pipeline, "client", None)
        reader = getattr(client, "get_controlnet_catalog", None)
        if not callable(reader):
            raise OpenPoseDispatchError(
                "runtime_unavailable",
                "This Forge client cannot read the ControlNet capability; the conditioned job was not dispatched.",
            )
        waiter = getattr(client, "await_controlnet_routes", None)
        if callable(waiter):
            # Only jobs that carry ControlNet units reach here. Forge registers the extension's routes shortly after
            # the main API is ready; wait (bounded) for them instead of refusing the first job after a managed start.
            waiter()
        raw = reader()
        raw = raw if isinstance(raw, Mapping) else {}

        def names(key: str) -> tuple[str, ...] | None:
            value = raw.get(key)
            return tuple(str(item) for item in value) if isinstance(value, list) else None

        version = raw.get("version")
        catalog = ControlNetCatalog(
            models=names("models"),
            modules=names("modules"),
            version=version if isinstance(version, int) and not isinstance(version, bool) else None,
        )
        if multi is not None:
            admission = admit_units(multi, catalog, controlnet_root=self._controlnet_root())
            return self._with_identity_files(admission, multi, pipeline)
        assert frozen is not None
        return admit_openpose(frozen, catalog, controlnet_root=self._controlnet_root())

    def _with_identity_files(
        self, admission: UnitsAdmission, multi: Any, pipeline: Any
    ) -> UnitsAdmission:
        """CL-0: refuse an identity job unless every pinned adapter, encoder and face-model file is in place and exact."""

        from src.image_backends.forge_identity_files import verify_for_backend

        def data_dir() -> Path:
            from src.image_backends.forge_klein_assets import resolve_owned_forge_data_dir

            return resolve_owned_forge_data_dir(
                str(getattr(getattr(pipeline, "client", None), "base_url", ""))
            )

        override = self._identity_forge_data_dir
        files = verify_for_backend(
            multi,
            controlnet_root=self._controlnet_root(),
            data_dir_resolver=(lambda: Path(override)) if override is not None else data_dir,
        )
        if not files:
            return admission
        return UnitsAdmission(
            admission.models, admission.record, {**admission.evidence, "identity": files}
        )

    # ------------------------------------------------------------------ module baseline (D110)

    def _requested_vae(self, request: ImageExecutionRequest) -> str:
        """The VAE the executor will be asked for on this stage ("" means Automatic)."""

        if request.stage_name == "txt2img":
            config = self._txt2img_executor_config(request)
        else:
            config = self._stage_executor_config(request)
        return normalize_vae_config_value(
            config.get("vae") if "vae" in config else config.get("vae_name")
        )

    def _normalize_module_baseline(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> dict[str, Any]:
        """Ordinary (non-Klein) Forge work must not inherit a previous job's persisted modules.

        Forge keeps ``forge_additional_modules`` until something overwrites it, and the executor's
        in-memory VAE cache cannot see a selection written by an earlier job or process. Read the
        endpoint's real selection before any model transition; a non-empty selection that is not
        exactly what this work needs (nothing for Automatic, the requested VAE otherwise) is replaced
        through the existing verified module write. An empty selection is left alone (an explicit VAE
        is then selected by the executor's normal path). Unreadable or unverifiable state refuses
        the stage before any dispatch; nothing is guessed and Forge is never restarted or edited.
        """

        client = getattr(pipeline, "client", None)
        reader = getattr(client, "get_additional_modules", None)
        setter = getattr(client, "set_additional_modules", None)
        if not callable(reader) or not callable(setter):
            raise ForgeVAEError(
                "This Forge client cannot read and select the module set; refusing to dispatch "
                f"{request.stage_name} without a verified module baseline."
            )
        observed = reader()
        if not isinstance(observed, list):
            raise ForgeVAEError(
                "Forge's current module selection could not be read; refusing to dispatch "
                f"{request.stage_name} without a verified module baseline."
            )
        requested_vae = self._requested_vae(request)
        desired = [requested_vae] if requested_vae else []
        event: dict[str, Any] = {
            "stage": request.stage_name,
            "job_id": request.job_id,  # attribution: this write (if any) is StableNew's, for this job/stage
            "observed_before": list(observed),
            "required": desired,
            "applied": False,
        }
        if not observed or module_set_key(observed) == module_set_key(desired):
            return event
        logger.warning(
            "[forge/module-baseline] job=%s stage=%s endpoint reports persistent modules %s; selecting %s "
            "before any model load (a StableNew-issued write)",
            request.job_id,
            request.stage_name,
            observed,
            desired or "Automatic (no modules)",
        )
        trace = getattr(pipeline, "_image_performance", None)
        measurement: AbstractContextManager[dict[str, Any]] = (
            trace.operation(
                "vae_switch",
                "forge_module_baseline",
                stage=request.stage_name,
                write_requested=True,
                target="forge_modules",
            )
            if isinstance(trace, ImagePerformanceTrace)
            else nullcontext({})
        )
        with measurement as evidence:
            if setter(list(desired)) is not True:
                evidence["outcome"] = "refused"
                raise ForgeVAEError(
                    f"Forge module selection {desired or 'Automatic'} was not applied; refusing to dispatch "
                    f"{request.stage_name} with stale modules {observed}."
                )
            after = reader()
            if not isinstance(after, list) or module_set_key(after) != module_set_key(desired):
                evidence["outcome"] = "refused"
                raise ForgeVAEError(
                    f"Forge reports modules {after} after selecting {desired or 'Automatic'}; refusing to "
                    f"dispatch {request.stage_name} with an unverified module baseline."
                )
            evidence["outcome"] = "verified"
        if isinstance(trace, ImagePerformanceTrace):
            pipeline._record_vae_switch()
        event["applied"] = True
        event["observed_after"] = list(after)
        return event

    # ------------------------------------------------------------------ dependency admission (PR-IMG-MODELS-150)

    def _component_evidence(self, filename: str) -> ComponentEvidence | None:
        """Header-only evidence for one served file, cached by its fingerprint; None when it cannot be stat-ed."""

        path = Path(filename)
        try:
            stat = path.stat()
        except OSError:
            return None
        key = (str(path), stat.st_size, stat.st_mtime_ns)
        cached = self._component_cache.get(key)
        if cached is None:
            cached = self._component_cache[key] = inspect_component_file(path)
        return cached

    def _dependency_gate(
        self, pipeline: Any, request: ImageExecutionRequest
    ) -> PolicyWarning | None:
        """Classify the selected checkpoint before anything is written (PR-IMG-MODELS-150, N1).

        A file that is positively a text encoder or VAE is still refused. A positively identified, unqualified
        multi-component checkpoint is no longer refused (owner decision N1, "warn, don't block"): its warning is
        returned and recorded on the result. Forge's module selection is left exactly as it is unless
        ``choose_modules`` finds a set its header evidence fixes (the operator's own matching selection, or one
        structurally matching listed file per dependency); that set is then selected with the job (MODEL-FIX),
        because the executor's checkpoint-switch reset would otherwise clear it.

        Read-only (``probe_model_readiness``: GET /sd-models, a bounded safetensors header and, only when a refusal is
        certain, GET /sd-modules and GET /options). It runs before the module baseline normalization (which would
        otherwise clear the very modules such a model needs) and before any generation POST. Unknown, unreadable or
        ambiguous evidence is "unverified": the previously supported generic behavior is preserved exactly. The exact
        Klein 4B checkpoint name is exempt (it keeps its profile path, or its prior generic path without one).
        """

        model_name = str(request.selected_model or "").strip()
        if not model_name or is_klein_transformer_name(model_name):
            return None
        readiness = probe_model_readiness(
            getattr(pipeline, "client", None), model_name, evidence=self._component_evidence
        )
        if request.stage_name == "adetailer" and readiness.reason_code == "served_file_ambiguous":
            raise ForgeUnsupportedIntentError(
                "Forge lists multiple files for the requested ADetailer checkpoint. "
                "Choose a uniquely named checkpoint in a fresh job."
            )
        if not readiness.blocks_dispatch:
            return None
        warning = unqualified_model_warning(readiness, webui_root=self._webui_root())
        if warning is None:
            logger.warning(
                "[forge/dependency-gate] job=%s stage=%s refused before any module write or generation POST: %s (%s)",
                request.job_id,
                request.stage_name,
                readiness.label,
                readiness.reason_code,
            )
            raise ForgeUnqualifiedModelError(readiness)
        logger.warning(
            "[forge/dependency-gate] job=%s stage=%s runs an unqualified model with Forge's modules left as they are: "
            "%s (%s)",
            request.job_id,
            request.stage_name,
            readiness.label,
            readiness.reason_code,
        )
        self._policy_warnings[request.job_id] = {
            **warning.as_dict(),
            "accepted": is_accepted(
                (request.context_metadata or {}).get("provenance"), warning.code, warning.subject
            ),
            "readiness": readiness.as_dict(),
        }
        choice = choose_modules(readiness)
        if choice is not None:
            self._module_choice[request.job_id] = choice
        return warning

    def _before_dispatch(self, pipeline: Any, request: ImageExecutionRequest) -> None:
        if request.stage_name == "txt2img" and (
            openpose_declared(request.execution_config)
            or request.execution_config.get("controlnet_units") is not None
        ):
            # Read-only and first: a refusal here happens before any module write or generation POST.
            admission = self._admit_openpose(pipeline, request)
            if isinstance(admission, UnitsAdmission):
                self._controlnet_units[request.job_id] = admission
            else:
                self._openpose[request.job_id] = admission
        profile = self._profile_for(request.backend_options)
        if profile is None:
            if request.stage_name in self.capabilities.stage_types:
                if self._dependency_gate(pipeline, request) is None:
                    self._module_baseline[request.job_id] = self._normalize_module_baseline(
                        pipeline, request
                    )
                else:
                    # N1 option (a): the modules this model needs are whatever the operator selected in Forge, unless
                    # the header evidence fixes them (MODEL-FIX): then that set is written with the job's own stage.
                    choice = self._module_choice.get(request.job_id)
                    self._module_baseline[request.job_id] = {
                        "stage": request.stage_name,
                        "job_id": request.job_id,
                        "applied": False,
                        "left_as_is": choice is None,
                        "reason": "unqualified_model_warning",
                        **({"module_choice": choice.as_dict()} if choice is not None else {}),
                    }
            return
        if isinstance(profile, ZImageProfile) and request.stage_name == "upscale":
            # Forge's extras upscale never loads or runs the Z-Image files: nothing to verify, select or read back, and
            # no host-memory warning for a model that is not being loaded (LIM-ZUP).
            return
        self._readiness[request.job_id] = check_klein_host_memory(
            profile, probe=self._memory_probe or read_host_memory
        )
        self._emit_memory_warning(pipeline, request, self._readiness[request.job_id].warnings)
        # What Forge will load, by bytes: the API names below are only supplementary evidence of selection.
        endpoint = str(getattr(getattr(pipeline, "client", None), "base_url", "") or "")
        if isinstance(profile, Flux1Profile):
            # Structure, not a name, admits the transformer; the module bytes are pinned (PR-IMG-FLUX-130).
            self._identity[request.job_id] = verify_flux1_assets(
                profile,
                client=pipeline.client,
                model_name=str(request.selected_model or ""),
                inspect=self._component_evidence,
            )
        else:
            self._identity[request.job_id] = (
                verify_zimage_assets(profile, client=pipeline.client)
                if isinstance(profile, ZImageProfile)
                else verify_klein_assets(profile, endpoint=endpoint)
            )
        self._assert_assets_listed(pipeline, profile)
        if isinstance(profile, ZImageProfile) and request.stage_name in ("adetailer", "img2img"):
            if "txt2img" not in request.stage_chain:
                # A re-work (no txt2img): nothing earlier in this job loaded the Z-Image files, so select the
                # checkpoint and modules here, as this profile's txt2img stage would, then read them back.
                pipeline._ensure_model_and_vae(
                    profile.transformer.filename,
                    None,
                    [asset.filename for asset in profile.modules],
                )
            # Otherwise the txt2img of this job selected them; read back that they still are.
            verify_zimage_dispatch_state(
                {"backend_options": request.backend_options}, pipeline.client
            )
        lora_tags = self._lora_evidence.get(request.job_id, ((), ()))[1]
        if lora_tags and isinstance(profile, ZImageProfile):
            # The pinned files are checked byte for byte; a LoRA admitted by its metadata is bound to the registry's file.
            pins = {asset.logical_name for asset in profile.loras}
            named = tuple(tag for tag in lora_tags if tag.name not in pins)
            served = verify_zimage_loras(
                profile,
                tuple(tag.name for tag in lora_tags if tag.name in pins),
                client=pipeline.client,
            )
            if named:
                served.update(self._assert_lora_served(pipeline, request, named))
            self._identity[request.job_id]["lora_served"] = served
        elif lora_tags:
            self._identity[request.job_id]["lora_served"] = self._assert_lora_served(
                pipeline, request
            )
        if request.stage_name == "img2img" and isinstance(profile, KleinProfile):
            self._verified_source[request.job_id] = self._verify_frozen_source(request)

    @staticmethod
    def _verify_frozen_source(request: ImageExecutionRequest) -> dict[str, Any]:
        """The source image must still be exactly the one frozen at Review admission (never refreshed)."""

        if request.input_image_path is None:
            raise KleinProfileError("A Klein edit needs its source image.")
        source = Path(request.input_image_path)
        wanted = os.path.normcase(os.path.abspath(source))
        provenance = request.context_metadata.get("provenance") or {}
        frozen = ""
        for item in (provenance.get("reprocess") or {}).get("source_items") or []:
            if os.path.normcase(os.path.abspath(str(item.get("input_image_path") or ""))) == wanted:
                marker = (item.get("metadata") or {}).get(KLEIN_EDIT_METADATA_KEY)
                frozen = (
                    str(marker.get("source_image_sha256") or "") if isinstance(marker, dict) else ""
                )
                break
        if not frozen:
            raise KleinProfileError(
                "The job does not carry the frozen SHA-256 of its Klein source image; refusing to edit an unverified source."
            )
        if not source.is_file():
            raise KleinProfileError(f"The Klein edit source image is missing: {source.name}")
        actual = _sha256_file(source)
        if actual != frozen:
            raise KleinProfileError(
                f"The Klein edit source image {source.name} changed after the job was admitted "
                f"(frozen SHA-256 {frozen}, current {actual}); refusing to dispatch."
            )
        return {
            "name": source.name,
            "sha256": actual,
            "frozen_sha256": frozen,
            "verified_before_dispatch": True,
        }

    @staticmethod
    def _assert_assets_listed(pipeline: Any, profile: ForgeExactModelProfile) -> None:
        """Read-only: refuse before any write if Forge does not list the exact installed assets.

        The executor swallows stage exceptions into a generic "no images" failure, so the actionable
        reason (what is missing and how to install it) is raised here, before anything is selected.
        """

        client = getattr(pipeline, "client", None)
        if isinstance(profile, (ZImageProfile, Flux1Profile)):
            return  # Strict served-path catalogs were already checked by verify_zimage_assets / verify_flux1_assets.
        install_hint = (
            "Install the exact qualified files with scripts/install_forge_klein_assets.ps1 "
            "(-SourceDir <folder holding them>)."
        )
        checks_modules = callable(getattr(client, "get_vae_models", None)) or callable(
            getattr(client, "get_module_catalog", None)
        )

        def missing_modules(modules: Any) -> list[str]:
            listed = {
                _name_key(str(m.get("model_name") or ""))
                for m in modules or []
                if isinstance(m, dict)
            }
            return [a.filename for a in profile.modules if _name_key(a.filename) not in listed]

        def lists_transformer(models: Any) -> bool:
            return not models or any(
                is_klein_transformer_name(str(entry.get(key) or ""))
                for entry in models
                if isinstance(entry, dict)
                for key in ("title", "model_name", "filename")
            )

        def pending(models: Any, modules: Any) -> str | None:
            missing = missing_modules(modules) if checks_modules else []
            if not lists_transformer(models if isinstance(models, list) else []):
                missing.append(profile.transformer.filename)
            return f"Forge does not list {', '.join(missing)} yet" if missing else None

        # Forge rebuilds these catalogs in place after a (re)start; a file not listed yet is re-read, bounded.
        models, modules = await_listed_catalogs(client, pending, label="Klein")
        if checks_modules:
            missing = missing_modules(modules)
            if missing:
                raise KleinProfileError(
                    f"Forge does not list the required module(s) {missing} ({SD_MODULES_ENDPOINT}). "
                    + install_hint
                )
        if not lists_transformer(models if isinstance(models, list) else []):
            raise KleinProfileError(
                f"Forge does not list the checkpoint {profile.transformer.filename}. "
                + install_hint
            )

    # ------------------------------------------------------------------ projection

    def _finalize_config(
        self, request: ImageExecutionRequest, config: dict[str, Any]
    ) -> dict[str, Any]:
        profile = self._profile_for(request.backend_options)
        if profile is None:
            choice = self._module_choice.get(request.job_id)
            if choice is not None and request.stage_name in ("txt2img", "img2img", "adetailer"):
                # The executor writes this complete set with the checkpoint and skips its "no VAE -> Automatic" reset.
                config = {**config, "additional_modules": list(choice.modules)}
            units = self._controlnet_units.get(request.job_id)
            if units is not None and request.stage_name == "txt2img":
                return {
                    **config,
                    UNITS_RUNTIME_KEY: {"models": units.models, "record": units.record},
                }
            admitted = self._openpose.get(request.job_id)
            if admitted is not None and request.stage_name == "txt2img":
                # The executor sends exactly the model name Forge advertised (never the operator's spelling).
                return {**config, RUNTIME_KEY: {"model": admitted.unit_model}}
            return config
        projected = dict(config)
        for key in ("vae", "sd_vae", "vae_name"):
            projected.pop(key, None)
        pipeline = dict(projected.get("pipeline") or {})
        for key in (
            "apply_global_positive_txt2img",
            "apply_global_negative_txt2img",
            "apply_global_negative_img2img",
            # complete, so the executor reads the frozen (empty) global terms of a re-work (no txt2img compile froze them)
            # rather than the mutable legacy default: a locked family sends no negative
            "apply_global_negative_adetailer",
            "apply_global_negative_upscale",
        ):
            pipeline[key] = False
        # A family profile runs the selected (structurally verified) transformer; an exact profile its pinned file.
        checkpoint = (
            str(request.selected_model or "")
            if isinstance(profile, Flux1Profile)
            else profile.transformer.filename
        )
        projected.update(
            model=checkpoint,
            sd_model_checkpoint=checkpoint,
            sampler_name=profile.sampler,
            scheduler=profile.scheduler,
            steps=profile.steps,
            cfg_scale=profile.cfg_scale,
            negative_prompt="",
            additional_modules=[asset.filename for asset in profile.modules],
            prompt_optimizer={"enabled": False},
            pipeline=pipeline,
            global_positive_prompt="",
            global_negative_prompt="",
            global_prompt_policy_source="frozen_njr",
        )
        if isinstance(profile, ZImageProfile):
            size = (request.width, request.height)
            size_ok = None not in size and zimage_size_allowed(profile, *size)
            width, height = size if size_ok else profile.geometries[0]
            if request.stage_name == "img2img":
                # A re-work keeps the size its stage froze (the picture's own, already judged); it has no txt2img size.
                width, height = projected.get("width", width), projected.get("height", height)
                for key in ("mask_image_path", "mask_path", "negative_adjust", "prompt_adjust"):
                    projected.pop(key, None)
            projected.update(
                backend_options=request.backend_options,
                distilled_cfg_scale=profile.distilled_cfg_scale,
                width=width,
                height=height,
                clip_skip=1,
                zimage_provenance={
                    "model_profile": profile.reference(),
                    "family": "z_image",
                    "forge_revision": profile.forge_revision,
                    "job_id": request.job_id,
                    "seed": request.seed,
                    "asset_identity": self._identity.get(request.job_id),
                    "qualification_status": profile.qualification_status,
                },
            )
        if isinstance(profile, Flux1Profile):
            steps, guidance = profile.run_values(config)  # v2: the job's own admitted values
            projected.update(
                backend_options=request.backend_options,
                steps=steps,
                distilled_cfg_scale=guidance,
                clip_skip=FLUX1_CLIP_SKIP,
            )
        if request.stage_name == "img2img" and isinstance(profile, KleinProfile):
            for key in ("mask_image_path", "mask_path", "negative_adjust", "prompt_adjust"):
                projected.pop(key, None)
            projected.update(
                denoising_strength=profile.edit_denoising_strength,
                width=request.width,
                height=request.height,
            )
        return projected

    # ------------------------------------------------------------------ evidence

    def execute(self, pipeline: Any, request: ImageExecutionRequest) -> ImageExecutionResult | None:
        try:
            result = super().execute(pipeline, request)
        except BaseException as exc:
            readiness = self._readiness.get(request.job_id)
            checker = getattr(request.cancel_token, "is_cancelled", None)
            if readiness is not None and not (callable(checker) and checker()):
                append_memory_warning(
                    exc, readiness.warnings
                )  # warn, don't block: the failure names it
            for scratch in (
                self._readiness,
                self._identity,
                self._verified_source,
                self._module_baseline,
                self._policy_warnings,
                self._module_choice,
                self._lora_evidence,
                self._openpose,
                self._controlnet_units,
            ):
                scratch.pop(request.job_id, None)
            raise
        profile = self._profile_for(request.backend_options)
        admitted = self._openpose.pop(request.job_id, None)
        units = self._controlnet_units.pop(request.job_id, None)
        if units is not None and result is not None:
            result.backend_metadata["controlnet_conditioning"] = units.evidence
        if admitted is not None and result is not None:
            result.backend_metadata["openpose_conditioning"] = admitted.evidence
        baseline = self._module_baseline.pop(request.job_id, None)
        self._module_choice.pop(request.job_id, None)
        if profile is None and result is not None and baseline is not None:
            result.backend_metadata["forge_module_baseline"] = baseline
        policy_warning = self._policy_warnings.pop(request.job_id, None)
        if result is not None and policy_warning is not None:
            result.backend_metadata["policy_warning"] = policy_warning
        readiness = self._readiness.pop(request.job_id, None)
        identity = self._identity.pop(request.job_id, None)
        verified_source = self._verified_source.pop(request.job_id, None)
        lora_state = self._lora_evidence.pop(request.job_id, ((), ()))
        if profile is None or result is None:
            return result
        mode = (
            ("img2img" if isinstance(profile, ZImageProfile) else MODE_SINGLE_REFERENCE_EDIT)
            if request.stage_name == "img2img"
            else request.stage_name
        )
        lora_blocks = self._lora_blocks(lora_state, identity)
        for block in lora_blocks:
            if block["observation"].get("consumed") is False:
                raise KleinProfileError(
                    f"Forge did not apply the LoRA '{block['name']}' to this model "
                    f"({block['observation'].get('line', 'adapter keys did not match')}); the generated image "
                    "does not reflect the requested LoRA, so the job is failed rather than recorded as a LoRA result."
                )
        lora_block = lora_blocks[0] if lora_blocks else None  # Klein admits one
        if isinstance(profile, ZImageProfile):
            evidence = {
                "model_profile": profile.reference(),
                "family": "z_image",
                "backend_id": profile.backend_id,
                "mode": mode,
                "forge_revision": profile.forge_revision,
                "qualification_status": profile.qualification_status,
                "transformer": {
                    "name": profile.transformer.filename,
                    "size": profile.transformer.size,
                    "sha256": profile.transformer.sha256,
                },
                "modules": [
                    {"name": a.filename, "size": a.size, "sha256": a.sha256}
                    for a in profile.modules
                ],
                "requested_parameters": {
                    "sampler_name": request.sampler,
                    "scheduler": request.scheduler,
                    "steps": request.steps,
                    "cfg_scale": request.cfg_scale,
                    "distilled_cfg_scale": profile.distilled_cfg_scale,
                    "width": request.width,
                    "height": request.height,
                    "seed": request.seed,
                },
                "job_id": request.job_id,
                "effective_request": result.raw_result.get("config"),
            }
            if request.stage_name == "upscale":
                # The extras upscale ran no checkpoint: say so, and record what it did take instead of the recipe.
                stage_settings = {
                    **(request.stage_config or {}),
                    **(request.stage_config or {}).get("extra", {}),
                }
                evidence["checkpoint_run"] = False
                evidence["requested_parameters"] = {
                    key: stage_settings.get(key)
                    for key in ("upscaler", "upscaling_resize", "upscale_mode")
                }
            if lora_blocks:
                evidence["loras"] = lora_blocks
        elif isinstance(profile, Flux1Profile):
            evidence = flux1_provenance(
                profile,
                model_name=str(request.selected_model or ""),
                config=request.execution_config,
            )
            if lora_blocks:
                evidence["loras"] = lora_blocks
        else:
            evidence = klein_provenance(profile, mode=mode, lora=lora_block)
        if readiness is not None:
            evidence["host_memory_before_dispatch"] = readiness.as_dict()
        evidence["observed"] = self._observe(
            pipeline
        )  # Forge's reported names: supplementary evidence
        if identity is not None:
            evidence["asset_identity"] = identity  # local size + SHA-256 of the files Forge loads
        if verified_source is not None:
            evidence["source_image"] = verified_source
        key = (
            "zimage_profile"
            if isinstance(profile, ZImageProfile)
            else FLUX1_PROVENANCE_KEY
            if isinstance(profile, Flux1Profile)
            else "klein_profile"
        )
        result.backend_metadata[key] = evidence
        return result

    def _lora_blocks(
        self,
        lora_state: tuple[tuple[KleinLoraDecision, ...], tuple[LoraTag, ...]],
        identity: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """Machine-path-free LoRA evidence per tag: logical name, weight, SHA-256, decision, observation."""

        decisions, tags = lora_state
        served = (identity or {}).get("lora_served") or {}
        return [
            {
                "name": tag.name,
                "requested_weight": tag.weight,
                "sha256": decision.sha256,
                "compatibility": {
                    "status": decision.status.value,
                    "evidence_source": decision.evidence_source,
                    "evidence_raw_value": decision.evidence_raw_value,
                },
                "served": served.get(tag.name),
                "observation": self._lora_log_observation(tag),
            }
            for tag, decision in zip(tags, decisions, strict=True)
        ]

    @staticmethod
    def _emit_memory_warning(
        pipeline: Any, request: ImageExecutionRequest, warnings: tuple[str, ...]
    ) -> None:
        """Show a low-memory warning on the job's status line once, before dispatch (best effort)."""

        emit = getattr(pipeline, "_emit_status_update", None)
        if not warnings or not callable(emit) or not request.job_id:
            return
        try:
            emit(
                {
                    "job_id": request.job_id,
                    "current_stage": request.stage_name,
                    "stage_detail": "Warning, running anyway: " + " ".join(warnings),
                }
            )
        except Exception:  # noqa: BLE001 - observability must never stop the job
            logger.debug("Could not show the low-memory warning on the status line", exc_info=True)

    @staticmethod
    def _observe(pipeline: Any) -> dict[str, Any]:
        """Read-only record of what Forge reports as active after the run (never raises)."""

        client = getattr(pipeline, "client", None)
        observed: dict[str, Any] = {}
        try:
            getter = getattr(client, "get_additional_modules", None)
            observed["modules"] = getter() if callable(getter) else None
            model = getattr(client, "get_current_model", None)
            observed["checkpoint"] = model() if callable(model) else None
        except Exception:
            logger.debug("Could not read Forge's active Klein modules", exc_info=True)
        return observed
