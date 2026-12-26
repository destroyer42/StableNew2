"""The SDXL side of the ComfyUI face pass: what its settings may say, its files, its graph and what the record names.

``comfy_face_pass`` (checks, loop) and ``comfy_face_pass_leg`` (runtime, proof, publish) are shared with FLUX.2 Klein and
reach the model only through an engine: this one, or ``comfy_klein_face_pass.KleinFacePass``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from src.image_backends.comfy_image_graphs import (
    SDXL_I2I_MASKED,
    SDXL_T2I,
    SdxlGraphSlots,
    sdxl_clip_layer,
)
from src.image_backends.comfy_sdxl_mapping import (
    ComfySdxlMappingError,
    LoraRequest,
    SamplingMap,
    map_sampling,
    translate_prompt,
)
from src.pipeline.eye_repair import LABEL as EYES

_SAME_SCHEDULER = "Use same scheduler"


@dataclass(frozen=True, slots=True)
class PassValues:
    """What one pass's settings become for the model that redraws it."""

    positive: str
    negative: str
    loras: tuple[LoraRequest, ...]
    sampling: SamplingMap
    steps: int
    cfg: float
    denoise: float
    #: The model runs every step, whatever the denoise (it starts at a lower noise level instead of a later step).
    runs_all_steps: bool = False
    #: Settings the pass names that this model does not use, as they were given.
    not_used: tuple[tuple[str, Any], ...] = ()


class PassRules(Protocol):
    """How a model reads a pass's settings (pure; asked again when the pass runs)."""

    #: What a setting this engine cannot do ends with, and what the whole refusal advises.
    @property
    def cannot(self) -> str: ...

    @property
    def advice(self) -> str: ...

    def size_problem(self, width: Any, height: Any) -> str: ...

    def value_problems(self, args: Mapping[str, Any]) -> list[str]: ...

    def values(
        self,
        args: Mapping[str, Any],
        *,
        positive: str,
        negative: str,
        where: str,
        scheduler: Any,
    ) -> tuple[PassValues | None, list[str]]: ...


class FacePassEngine(Protocol):
    """One job's redraws on one model; ``comfy_face_pass_leg`` calls these in this order."""

    #: The run profile (its display name, floors and time limit) and the record's reference to it.
    profile: Any

    @property
    def rules(self) -> PassRules: ...

    @property
    def warm_key(self) -> tuple[str, ...]: ...

    @property
    def vae_name(self) -> str: ...

    @property
    def latent_factor(self) -> int:
        """Pixels per latent cell, for the mask."""

    @property
    def black_advice(self) -> str:
        """What to do about a black redraw."""

    def resolve_files(self, plans: Sequence[Any]) -> None: ...

    def file_paths(self) -> list[Any]: ...

    def bind(self, info: Any, plans: Sequence[Any]) -> list[str]: ...

    def build(
        self, plan: Any, *, seed: int, size: tuple[int, int], prefix: str, crop: str, mask: str
    ) -> dict[str, dict[str, Any]]: ...

    def graph_for(self, plan: Any = None) -> Any:
        """The frozen graph this pass sends; without a pass, the one the record names."""

    def pass_record(self, plan: Any) -> dict[str, Any]: ...

    def record(self) -> dict[str, Any]: ...

    def metadata(self) -> dict[str, Any]: ...

    def run_config(self, config: Mapping[str, Any]) -> dict[str, Any]: ...


def range_problems(args: Mapping[str, Any], checks: Sequence[tuple[str, str, float]]) -> list[str]:
    problems = []
    for name, key, high in checks:
        value = args.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= high:
            problems.append(f"{name} {value!r} must be a number from 0 to {high:g}")
    return problems


class SdxlPassRules:
    cannot = "needs Forge"
    advice = "Choose Forge as the image engine for it."
    #: EYE-REPAIR-PASS: the eye repair was rated with SDXL only; the other models' rules do not have this.
    repairs_eyes = True

    def __init__(
        self,
        model: Any,
        lora_resolver: Any = None,
        embedding_names: Iterable[str] = (),
        negative_embedding_names: Iterable[str] = (),
    ) -> None:
        self._model = model
        self._lora_resolver = lora_resolver
        self._names = tuple(embedding_names)
        self._negative_names = tuple(negative_embedding_names)

    def size_problem(self, width: Any, height: Any) -> str:
        if any(type(side) is not int or side <= 0 or side % 8 for side in (width, height)):
            return f"redraw size {width}x{height} is not a multiple of 8"
        return ""

    def value_problems(self, args: Mapping[str, Any]) -> list[str]:
        from src.image_backends.comfy_sdxl_profile import MAX_STEPS

        steps = args.get("ad_steps")
        problems = []
        if type(steps) is not int or not 1 <= steps <= MAX_STEPS:
            problems.append(f"steps {steps!r} must be a whole number from 1 to {MAX_STEPS}")
        return problems + range_problems(
            args, (("CFG", "ad_cfg_scale", 100), ("denoise", "ad_denoising_strength", 1))
        )

    def values(
        self,
        args: Mapping[str, Any],
        *,
        positive: str,
        negative: str,
        where: str,
        scheduler: Any,
    ) -> tuple[PassValues | None, list[str]]:
        from src.image_backends.comfy_sdxl_profile import MAX_LORAS, SdxlComfyError, _enforce_fit
        from src.pipeline.stages.adetailer_request import normalize_scheduler

        try:
            own_scheduler = args.get("ad_scheduler")
            if own_scheduler == _SAME_SCHEDULER:
                # As in Forge's payload: the stage's scheduler, or none when that says "inherit" too.
                shared = normalize_scheduler(scheduler)
                own_scheduler = None if shared == _SAME_SCHEDULER else shared
            sampling = map_sampling(args.get("ad_sampler"), own_scheduler)
            text = translate_prompt(positive, embedding_names=self._names, what=f"{where} prompt")
            negative_text = translate_prompt(
                negative, embedding_names=self._negative_names, what=f"{where} negative prompt"
            )
            _enforce_fit(positive, self._lora_resolver, self._model)
        except (ComfySdxlMappingError, SdxlComfyError) as exc:
            return None, [str(exc)]
        found = []
        if not text.text.strip():
            found.append("the prompt has no text besides its LoRA tags")
        if negative_text.loras:
            found.append("the negative prompt carries a LoRA tag")
        if len(text.loras) > MAX_LORAS:
            found.append(f"at most {MAX_LORAS} LoRAs are supported")
        if found or self.value_problems(args):
            return None, found
        return PassValues(
            positive=text.text,
            negative=negative_text.text,
            loras=text.loras,
            sampling=sampling,
            steps=int(args["ad_steps"]),
            cfg=float(args["ad_cfg_scale"]),
            denoise=float(args["ad_denoising_strength"]),
        ), []


def sdxl_warm_key(backend_id: str) -> tuple[str, ...]:
    """The warm hold's key for every SDXL graph: they share one loaded checkpoint."""

    return (backend_id, SDXL_T2I.graph_id, str(SDXL_T2I.version))


class SdxlFacePass:
    latent_factor = 8
    black_advice = (
        "The checkpoint may be damaged; choose Forge as the image engine for this picture."
    )

    def __init__(self, backend: Any, request: Any) -> None:
        from src.image_backends.comfy_sdxl_profile import SDXL_RUN_PROFILE, require_sdxl_checkpoint

        require_sdxl_checkpoint(request.selected_model, backend._family_lookup)
        found = (request.context_metadata or {}).get("provenance")
        names = found if isinstance(found, Mapping) else {}
        self.rules = SdxlPassRules(
            request.selected_model,
            backend._lora_resolver,
            names.get("positive_embeddings") or (),
            names.get("negative_embeddings") or (),
        )
        self.profile: Any = SDXL_RUN_PROFILE
        self.warm_key = sdxl_warm_key(backend.backend_id)
        self._assets = backend._sdxl_assets
        self._model = str(request.selected_model).strip()
        self._base = _base_settings(request)
        self.vae_name = _vae_name(request, self._base)
        self._checkpoint: Any = None
        self._vae: Any = None
        self._loras: dict[str, Any] = {}
        self._clip_skip = 1
        self._slots: dict[str, dict[str, Any]] = {}

    def resolve_files(self, plans: Sequence[Any]) -> None:
        from src.image_backends.comfy_sdxl_assets import SdxlAssetResolver

        names = list(dict.fromkeys(item.name for plan in plans for item in plan.loras))
        self._checkpoint, loras, self._vae = (self._assets or SdxlAssetResolver()).resolve_all(
            self._model, names, self.vae_name
        )
        self._loras = dict(zip(names, loras, strict=True))
        self._clip_skip = _clip_skip(self._base)

    def file_paths(self) -> list[Any]:
        used = [self._checkpoint, *self._loras.values(), self._vae]
        return [file.path for file in used if file is not None]

    def bind(self, info: Any, plans: Sequence[Any]) -> list[str]:
        """Take the names as this ComfyUI lists them; the problems that stop the graph from running on it."""

        from src.image_backends.comfy_image_readiness import listed_option, probe_sdxl_graph

        problems: list[str] = []

        def listed(node_class: str, input_name: str, file: Any) -> str:
            name = str(file.comfy_name)
            found = (
                listed_option(info, node_class, input_name, name)
                if isinstance(info, Mapping)
                else None
            )
            if found is None:
                problems.append(f"ComfyUI does not list '{name}' for {node_class}.{input_name}")
            return found or name

        shared = {
            "checkpoint": listed("CheckpointLoaderSimple", "ckpt_name", self._checkpoint),
            "vae": listed("VAELoader", "vae_name", self._vae) if self._vae is not None else "",
        }
        for plan in plans:
            self._slots[plan.label] = {
                **shared,
                "loras": tuple(
                    (listed("LoraLoader", "lora_name", self._loras[item.name]), item.weight)
                    for item in plan.loras
                ),
            }
            probe = self.build(
                plan, seed=0, size=(1024, 1024), prefix="probe", crop="image", mask="mask"
            )
            problems.extend(probe_sdxl_graph(probe, SDXL_I2I_MASKED.required_node_classes, info))
        return problems

    def build(
        self, plan: Any, *, seed: int, size: tuple[int, int], prefix: str, crop: str, mask: str
    ) -> dict[str, dict[str, Any]]:
        return SDXL_I2I_MASKED.build(
            SdxlGraphSlots(
                **self._slots[plan.label],
                positive=plan.positive,
                negative=plan.negative,
                seed=seed,
                steps=plan.steps,
                cfg=plan.cfg,
                sampler=plan.sampling.sampler,
                scheduler=plan.sampling.scheduler,
                width=size[0],
                height=size[1],
                # The eye repair's own words have no CLIP skip of the picture's to follow.
                clip_skip=1 if plan.label == EYES else self._clip_skip,
                filename_prefix=prefix,
                input_image=crop,
                start_step=plan.start_step,
                mask_image=mask,
            )
        )

    def graph_for(self, plan: Any = None) -> Any:
        return SDXL_I2I_MASKED

    def pass_record(self, plan: Any) -> dict[str, Any]:
        return {
            "loras": [
                {**self._loras[item.name].evidence(), "weight": item.weight} for item in plan.loras
            ]
        }

    def record(self) -> dict[str, Any]:
        return {
            "clip_skip": self._clip_skip,
            "clip_layer": sdxl_clip_layer(self._clip_skip),
            "assets": {
                "checkpoint": self._checkpoint.evidence(),
                "vae": self._vae.evidence() if self._vae is not None else None,
            },
        }

    def metadata(self) -> dict[str, Any]:
        return {}

    def run_config(self, config: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "sampler_name": config.get("adetailer_sampler", "DPM++ 2M Karras"),
            "scheduler": config.get("scheduler"),
            "steps": config.get("adetailer_steps", 14),
            "cfg_scale": config.get("adetailer_cfg", 5.5),
            "denoising_strength": config.get("adetailer_denoise", 0.32),
        }


def _base_settings(request: Any) -> list[Mapping[str, Any]]:
    """Where the picture's CLIP skip and VAE are set: the job's txt2img stage first, then the job itself."""

    job = request.execution_config or {}
    stage = job.get("txt2img")
    return [part for part in (stage, job) if isinstance(part, Mapping)]


def _clip_skip(sources: Sequence[Mapping[str, Any]]) -> int:
    from src.image_backends.comfy_face_pass import FacePassError
    from src.image_backends.comfy_sdxl_profile import MAX_CLIP_SKIP

    value = next((part["clip_skip"] for part in sources if part.get("clip_skip") is not None), 1)
    if type(value) is not int or not 1 <= value <= MAX_CLIP_SKIP:
        raise FacePassError(f"CLIP skip {value!r} is outside 1..{MAX_CLIP_SKIP}")
    return value


def _vae_name(request: Any, sources: Sequence[Mapping[str, Any]]) -> str:
    from src.image_backends.comfy_sdxl_profile import _NO_VAE

    value = request.selected_vae or next((part["vae"] for part in sources if part.get("vae")), "")
    text = str(value or "").strip()
    return "" if text.lower() in _NO_VAE else text


__all__ = [
    "FacePassEngine",
    "PassRules",
    "PassValues",
    "SdxlFacePass",
    "SdxlPassRules",
    "range_problems",
    "sdxl_warm_key",
]
