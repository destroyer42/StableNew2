"""COMFY-ZIMAGE-LEG: Z-Image Turbo as the model of the ComfyUI face and hand pass.

The pass itself (detector, masks, crops, paste, proof, record) is ``comfy_face_pass`` and its leg, shared with SDXL and
Klein. This module says what a pass's settings mean for Z-Image, finds its files and builds its graph
(``comfy_zimage_rework_graphs``).

The rules are Forge's (``validate_zimage_adetailer``): the job's own checkpoint, the locked recipe at shift 9, no
ControlNet, and no LoRA tag in the pass's own prompt. A pass without its own prompt uses the picture's words, with the
picture's pinned LoRAs. Strength starts at the same step as on Forge. A negative prompt has no effect at CFG 1 on either
engine; it is not sent, and the record names it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from src.image_backends.comfy_face_pass_sdxl import PassValues, range_problems
from src.image_backends.comfy_qwen_image_lora import strip_lora_tags
from src.image_backends.comfy_sdxl_img2img import ADETAILER, stage_settings
from src.image_backends.comfy_sdxl_mapping import LoraRequest, SamplingMap
from src.image_backends.comfy_zimage_graphs import (
    ZImageComfyGraph,
    check_zimage_comfy_installation,
    probe_zimage_comfy_graph,
)
from src.image_backends.comfy_zimage_profile import (
    ZImageComfyProfile,
    ZImageComfyProfileError,
    zimage_comfy_loras,
    zimage_comfy_stage_words,
)
from src.image_backends.comfy_zimage_rework_graphs import (
    build_zimage_rework_graph,
    zimage_rework_graph,
)
from src.image_backends.forge_klein_profile import _model_key
from src.image_backends.forge_zimage_profile import (
    ZImageProfileError,
    validate_zimage_adetailer,
    zimage_size_allowed,
)

_MODEL_SETTINGS = ("model", "adetailer_checkpoint_model", "sd_model_checkpoint")


class ZImagePassRules:
    cannot = "is not supported for Z-Image Turbo on ComfyUI"
    advice = "Change the setting, switch the face pass off, or choose Forge as the image engine."

    def __init__(self, profile: ZImageComfyProfile) -> None:
        self._profile = profile

    def size_problem(self, width: Any, height: Any) -> str:
        if zimage_size_allowed(self._profile.forge, width, height):
            return ""
        rule = self._profile.size_range
        assert rule is not None  # every published profile has a range
        return f"redraw size {width}x{height}: it takes {rule.describe()}"

    def value_problems(self, args: Mapping[str, Any]) -> list[str]:
        return range_problems(args, (("denoise", "ad_denoising_strength", 1),))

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
        try:
            tags = zimage_comfy_loras(profile, positive)
        except ZImageComfyProfileError as exc:
            return None, [str(exc)]
        text = strip_lora_tags(positive).strip() if tags else positive.strip()
        if not text:
            return None, ["the prompt is empty"]
        if self.value_problems(args):
            return None, []
        recipe = (
            ("steps", "ad_steps", profile.steps),
            ("cfg_scale", "ad_cfg_scale", profile.cfg_scale),
        )
        not_used = [
            (name, args[key])
            for name, key, own in recipe
            if args.get(key) is not None and args[key] != own
        ]
        if negative.strip():
            not_used.append(("negative_prompt", negative.strip()))
        return PassValues(
            positive=text,
            negative="",
            loras=tuple(LoraRequest(tag.name, tag.weight) for tag in tags),
            sampling=SamplingMap(profile.sampler, profile.scheduler, ()),
            steps=profile.steps,
            cfg=profile.cfg_scale,
            denoise=float(args["ad_denoising_strength"]),
            runs_all_steps=False,
            not_used=tuple(not_used),
        ), []


def check_zimage_face_settings(profile: ZImageComfyProfile, settings: Mapping[str, Any]) -> None:
    """Forge's own check of a Z-Image face pass stage, with this profile's model name read as the file it loads."""

    if "adetailer" not in profile.modes:
        raise ZImageComfyProfileError(
            f"{profile.display_name} v{profile.version} {zimage_comfy_stage_words(profile)}"
        )

    def on_forge(name: Any) -> Any:
        same = _model_key(str(name or "")) == _model_key(profile.model_name)
        return profile.forge.transformer.filename if same else name

    stage = dict(settings)
    stage.update({key: on_forge(stage[key]) for key in _MODEL_SETTINGS if key in stage})
    selection = stage.get("adetailer_checkpoint_selection")
    if isinstance(selection, Mapping):
        stage["adetailer_checkpoint_selection"] = {
            **selection,
            "checkpoint": on_forge(selection.get("checkpoint")),
        }
    try:
        validate_zimage_adetailer(stage, profile.forge)
    except ZImageProfileError as exc:
        text = str(exc).replace(profile.forge.display_name, profile.display_name, 1)
        raise ZImageComfyProfileError(text) from exc


def validate_zimage_face_pass_njr(profile: ZImageComfyProfile, njr: Any) -> None:
    """Refuse, before the job waits in the queue, a face pass that Z-Image cannot run on ComfyUI (pure)."""

    from src.image_backends.comfy_face_pass import validate_face_pass

    for stage in getattr(njr, "stage_chain", None) or ():
        if stage.stage_type != ADETAILER or not getattr(stage, "enabled", False):
            continue
        settings = stage_settings(stage.to_dict())
        check_zimage_face_settings(profile, settings)
        validate_face_pass(
            {**settings, "backend_options": getattr(njr, "backend_options", None)},
            prompt=str(getattr(njr, "positive_prompt", "") or ""),
            negative_prompt=str(getattr(njr, "negative_prompt", "") or ""),
            model=profile.model_name,
            rules=ZImagePassRules(profile),
        )


class ZImageFacePass:
    """``FacePassEngine`` for one job on Z-Image Turbo."""

    latent_factor = 8
    vae_name = ""
    black_advice = "Switch the face pass off for this picture, or try it again with another seed."

    def __init__(self, backend: Any, request: Any) -> None:
        profile = backend._require_zimage_comfy_profile(
            request.backend_options, request.selected_model
        )
        check_zimage_face_settings(profile, stage_settings(request.stage_config or {}))
        self.profile: Any = profile
        self.rules = ZImagePassRules(profile)
        # The key of every Z-Image picture: the pass uses the three files that are already loaded.
        self.warm_key = (backend.backend_id, profile.profile_id)
        self._backend = backend
        self._installation: Any = None
        self._files: dict[str, dict[str, Any]] = {}
        self._listed: dict[str, str] = {}
        self._first: Any = None

    def resolve_files(self, plans: Sequence[Any]) -> None:
        from src.image_backends.comfy_image_backend import ComfyImageUnavailable

        self._first = plans[0]
        for plan in plans:
            files = self._backend._zimage_comfy_tag_files(self.profile, plan.loras)
            self._files.update(
                {item.name: file for item, file in zip(plan.loras, files, strict=True)}
            )
        injected = self._backend._installation
        self._installation = (
            injected(self.profile)
            if injected is not None
            else check_zimage_comfy_installation(self.profile, verify_sha256=True)
        )
        if not self._installation.ready:
            raise ComfyImageUnavailable(
                f"{self.profile.display_name} is not installed: {self._installation.summary}"
            )

    def file_paths(self) -> list[Any]:
        return list(self._installation.paths.values())

    def graph_for(self, plan: Any = None) -> ZImageComfyGraph:
        plan = plan or self._first
        return zimage_rework_graph(self.profile, masked=True, loras=len(plan.loras))

    def bind(self, info: Any, plans: Sequence[Any]) -> list[str]:
        problems: list[str] = []
        for plan in plans:
            problems.extend(probe_zimage_comfy_graph(self.profile, self.graph_for(plan), info))
        listed, missing = self._backend._zimage_comfy_listed(info, self._files.values())
        self._listed = dict(zip(self._files, listed, strict=False)) if not missing else {}
        return [*problems, *missing]

    def build(
        self, plan: Any, *, seed: int, size: tuple[int, int], prefix: str, crop: str, mask: str
    ) -> dict[str, dict[str, Any]]:
        return build_zimage_rework_graph(
            self.profile,
            prompt=plan.positive,
            seed=seed,
            start_step=plan.start_step,
            picture=crop,
            mask=mask,
            filename_prefix=prefix,
            loras=tuple((self._listed[item.name], item.weight) for item in plan.loras),
        )

    def pass_record(self, plan: Any) -> dict[str, Any]:
        return {
            "loras": [{**self._files[item.name], "weight": item.weight} for item in plan.loras],
            "graph": self.graph_for(plan).reference(),
        }

    def record(self) -> dict[str, Any]:
        return {
            "shift": self.profile.shift,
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
            "distilled_cfg_scale": self.profile.shift,
            "denoising_strength": self._first.denoise,
        }


__all__ = [
    "ZImageFacePass",
    "ZImagePassRules",
    "check_zimage_face_settings",
    "validate_zimage_face_pass_njr",
]
