"""KLEIN-FACE-PASS: FLUX.2 Klein 4B as the model of the ComfyUI face and hand pass.

The pass itself (detector, masks, crops, paste, proof, record) is ``comfy_face_pass`` and its leg, shared with SDXL. This
module says what a pass's settings mean for Klein, finds its files and builds its graph (``comfy_klein_face_graphs``).

Used from the pass: prompt, negative words (through NAG), one LoRA made for Klein 4B, seed, denoise and every mask setting.
Not used, and named in the record: sampler, scheduler, steps and CFG, because Klein 4B is distilled for one recipe.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from src.image_backends.comfy_face_pass_sdxl import PassValues, range_problems
from src.image_backends.comfy_klein_face_graphs import (
    METHOD_MASKED,
    METHODS,
    build_face_redraw_graph,
    face_redraw_graph,
)
from src.image_backends.comfy_klein_graphs import (
    KleinComfyGraph,
    check_klein_comfy_installation,
    probe_klein_comfy_graph,
)
from src.image_backends.comfy_klein_lora import klein_comfy_lora_selection
from src.image_backends.comfy_klein_profile import (
    KleinComfyProfile,
    KleinComfyProfileError,
    check_klein_comfy_negative,
)
from src.image_backends.comfy_qwen_image_lora import strip_lora_tags
from src.image_backends.comfy_sdxl_img2img import ADETAILER, stage_settings
from src.image_backends.comfy_sdxl_mapping import LoraRequest, SamplingMap
from src.image_backends.size_range import size_allowed, size_refusal

#: Which redraw graph to send. Only the trial harness sets it; a job without it uses ``masked``.
METHOD_KEY = "adetailer_klein_redraw"
#: The pass's own sampling settings, which Klein's locked recipe replaces.
_NOT_USED = {
    "sampler": "ad_sampler",
    "scheduler": "ad_scheduler",
    "steps": "ad_steps",
    "cfg_scale": "ad_cfg_scale",
}


def redraw_method(settings: Mapping[str, Any]) -> str:
    method = settings.get(METHOD_KEY) or METHOD_MASKED
    if method not in METHODS:
        raise KleinComfyProfileError(
            f"unknown Klein redraw method {method!r}; use one of {', '.join(METHODS)}"
        )
    return str(method)


class KleinPassRules:
    cannot = "is not supported for FLUX.2 Klein"
    advice = "Change the setting, or switch the face pass off for this model."

    def __init__(self, profile: KleinComfyProfile, lora_resolver: Any = None) -> None:
        self._profile = profile
        self._lora_resolver = lora_resolver
        #: What the fit check said, per LoRA name.
        self.decisions: dict[str, Any] = {}

    def size_problem(self, width: Any, height: Any) -> str:
        if type(width) is int and type(height) is int:
            if size_allowed((), self._profile.size_range, width, height):
                return ""
            reason = size_refusal((), self._profile.size_range, width, height)
        else:
            reason = "both sides must be whole numbers"
        return f"redraw size {width}x{height}: {reason}"

    def value_problems(self, args: Mapping[str, Any]) -> list[str]:
        problems = range_problems(args, (("denoise", "ad_denoising_strength", 1),))
        if not problems and not args["ad_denoising_strength"]:
            problems.append("denoise 0 redraws nothing; use a value above 0")
        return problems

    def values(
        self,
        args: Mapping[str, Any],
        *,
        positive: str,
        negative: str,
        where: str,
        scheduler: Any,
    ) -> tuple[PassValues | None, list[str]]:
        profile = self._profile
        problems, decisions, tags = klein_comfy_lora_selection(
            profile, positive, resolver=self._lora_resolver
        )
        text = (strip_lora_tags(positive) if tags else positive).strip()
        if not text and not tags:
            problems.append("the prompt is empty")
        try:
            check_klein_comfy_negative(profile, negative, text)
        except KleinComfyProfileError as exc:
            problems.append(str(exc))
        if problems or self.value_problems(args):
            return None, problems
        self.decisions.update(zip((tag.name for tag in tags), decisions, strict=True))
        return PassValues(
            positive=text,
            negative=negative.strip(),
            loras=tuple(LoraRequest(tag.name, tag.weight) for tag in tags),
            sampling=SamplingMap(profile.sampler, profile.scheduler, ()),
            steps=profile.steps,
            cfg=profile.cfg_scale,
            denoise=float(args["ad_denoising_strength"]),
            runs_all_steps=True,
            not_used=tuple((name, args.get(key)) for name, key in _NOT_USED.items()),
        ), []


def validate_klein_face_pass_njr(
    profile: KleinComfyProfile, njr: Any, lora_resolver: Any = None
) -> None:
    """Refuse, before the job waits in the queue, a face pass whose settings Klein cannot run (pure)."""

    from src.image_backends.comfy_face_pass import validate_face_pass

    stage = next(
        (
            item
            for item in getattr(njr, "stage_chain", None) or ()
            if item.stage_type == ADETAILER and getattr(item, "enabled", False)
        ),
        None,
    )
    if stage is None or not profile.supports_face_pass:
        return
    settings = stage_settings(stage.to_dict())
    redraw_method(settings)
    validate_face_pass(
        settings,
        prompt=str(getattr(njr, "positive_prompt", "") or ""),
        negative_prompt=str(getattr(njr, "negative_prompt", "") or ""),
        model=profile.model_name,
        rules=KleinPassRules(profile, lora_resolver),
    )


class KleinFacePass:
    """``FacePassEngine`` for one job on Klein."""

    latent_factor = 16
    vae_name = ""
    black_advice = "Switch the face pass off for this picture, or try it again with another seed."

    def __init__(self, backend: Any, request: Any) -> None:
        profile = backend._require_klein_comfy_profile(
            request.backend_options, request.selected_model
        )
        if not profile.supports_face_pass:
            raise KleinComfyProfileError(
                f"{profile.display_name} v{profile.version} has no face pass"
            )
        self.profile: Any = profile
        self.rules = KleinPassRules(profile, backend._lora_resolver)
        # The key of every Klein picture: the pass uses the three files that are already loaded.
        self.warm_key = (backend.backend_id, profile.profile_id)
        self._backend = backend
        self._method = redraw_method(stage_settings(request.stage_config or {}))
        self._installation: Any = None
        self._files: dict[str, dict[str, Any]] = {}
        self._listed: dict[str, str] = {}
        self._first: Any = None

    def resolve_files(self, plans: Sequence[Any]) -> None:
        from src.image_backends.comfy_image_backend import ComfyImageUnavailable

        self._first = plans[0]
        for plan in plans:
            files = self._backend._klein_comfy_lora_files(
                self.profile, plan.loras, [self.rules.decisions[item.name] for item in plan.loras]
            )
            self._files.update(
                {item.name: file for item, file in zip(plan.loras, files, strict=True)}
            )
        injected = self._backend._installation
        self._installation = (
            injected(self.profile)
            if injected is not None
            else check_klein_comfy_installation(self.profile, verify_sha256=True)
        )
        if not self._installation.ready:
            raise ComfyImageUnavailable(
                f"{self.profile.display_name} is not installed: {self._installation.summary}"
            )

    def file_paths(self) -> list[Any]:
        return list(self._installation.paths.values())

    def graph_for(self, plan: Any = None) -> KleinComfyGraph:
        plan = plan or self._first
        return face_redraw_graph(
            method=self._method, negative=bool(plan.negative), lora=bool(plan.loras)
        )

    def bind(self, info: Any, plans: Sequence[Any]) -> list[str]:
        from src.image_backends.comfy_image_readiness import listed_option

        problems: list[str] = []
        for plan in plans:
            problems.extend(probe_klein_comfy_graph(self.profile, self.graph_for(plan), info))
        for name, file in self._files.items():
            found = (
                listed_option(info, "LoraLoaderModelOnly", "lora_name", file["comfy_name"])
                if isinstance(info, Mapping)
                else None
            )
            if found is None:
                problems.append(f"ComfyUI does not list the LoRA '{file['comfy_name']}'")
            else:
                self._listed[name] = found
        return problems

    def build(
        self, plan: Any, *, seed: int, size: tuple[int, int], prefix: str, crop: str, mask: str
    ) -> dict[str, dict[str, Any]]:
        return build_face_redraw_graph(
            self.profile,
            prompt=plan.positive,
            negative=plan.negative,
            seed=seed,
            denoise=plan.denoise,
            crop=crop,
            mask=mask,
            filename_prefix=prefix,
            loras=tuple((self._listed[item.name], item.weight) for item in plan.loras),
            method=self._method,
        )

    def pass_record(self, plan: Any) -> dict[str, Any]:
        return {
            "loras": [{**self._files[item.name], "weight": item.weight} for item in plan.loras],
            "graph": self.graph_for(plan).reference(),
        }

    def record(self) -> dict[str, Any]:
        return {
            "redraw_method": self._method,
            "assets": {
                "paths": dict(self._installation.paths),
                "sha256_verified": self._installation.sha256_verified,
            },
        }

    def metadata(self) -> dict[str, Any]:
        return {
            "model_profile": self.profile.reference(),
            "model_identity": {"files": {a.filename: a.sha256 for a in self.profile.assets}},
        }

    def run_config(self, config: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "sampler_name": self.profile.sampler,
            "scheduler": self.profile.scheduler,
            "steps": self.profile.steps,
            "cfg_scale": self.profile.cfg_scale,
            "denoising_strength": self._first.denoise,
        }


__all__ = [
    "METHOD_KEY",
    "KleinFacePass",
    "KleinPassRules",
    "redraw_method",
    "validate_klein_face_pass_njr",
]
