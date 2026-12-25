"""COMFY-FACEPASS row 5: the face and hand pass with ComfyUI as the engine of the redraw only.

The app finds the faces and hands, builds the masks, cuts each crop and pastes the result back; ComfyUI receives one crop
and one mask per prompt (``docs/work_packages/COMFY-FACEPASS_design.md``, sections 3 to 7). The pass's prompts and arguments
are the ones Forge would get (``stages/adetailer_request``), and its answer is the evidence Forge's companion returns, so
``verify_and_composite`` proves here too that nothing outside the masks changed.

Nothing here calls an engine: ``plan_passes`` checks the work, ``run_passes`` is the loop over the masks.
``comfy_face_pass_leg`` gives ``ComfyImageBackend`` the rest.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from PIL import Image

from src.image_backends.comfy_sdxl_img2img import SdxlImg2ImgError, img2img_start_step
from src.image_backends.comfy_sdxl_mapping import (
    ComfySdxlMappingError,
    LoraRequest,
    SamplingMap,
    map_sampling,
    translate_prompt,
)
from src.pipeline.adetailer_localized import (
    LOCALIZED_ONLY,
    SCHEMA,
    LocalizedRefinementError,
    encode_png,
    execution_mode,
    localized_refusals,
    pixel_sha256,
)

if TYPE_CHECKING:
    from src.pipeline.face_pass_regions import Crop
    from src.pipeline.stages.adetailer_request import PassArguments, PassPrompts

COMPANION_VERSION = "comfy-facepass/1"
_SAME_SCHEDULER = "Use same scheduler"
_FILL_IN = "[PROMPT]"
PASS_LABELS = {"face": "face pass", "hands": "hand pass"}
_CORE_KEYS = frozenset(
    {
        *("ad_model", "ad_tab_enable", "ad_prompt", "ad_negative_prompt", "ad_confidence"),
        *("ad_mask_filter_method", "ad_mask_k", "ad_mask_min_ratio", "ad_mask_max_ratio"),
        *("ad_dilate_erode", "ad_mask_merge_invert", "ad_mask_blur", "ad_x_offset", "ad_y_offset"),
        *("ad_inpaint_only_masked", "ad_inpaint_only_masked_padding"),
        *("ad_use_inpaint_width_height", "ad_inpaint_width", "ad_inpaint_height"),
        *("ad_use_steps", "ad_steps", "ad_use_cfg_scale", "ad_cfg_scale", "ad_denoising_strength"),
        *("ad_use_sampler", "ad_sampler", "ad_scheduler"),
    }
)
#: Off values of the extension's other arguments (pass checkpoint, VAE, ControlNet, noise multiplier, restore face, ...).
_OFF = (None, False, "", 0, "None", "none")


class FacePassError(SdxlImg2ImgError):
    """Face or hand pass work that the ComfyUI backend cannot run as Forge would (the message says why)."""


# -- settings -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PassPlan:
    """One requested pass with every value its redraws need."""

    label: str
    args: Mapping[str, Any]
    positive: str
    negative: str
    loras: tuple[LoraRequest, ...]
    sampling: SamplingMap
    steps: int
    cfg: float
    denoise: float

    @property
    def start_step(self) -> int:
        return img2img_start_step(self.steps, self.denoise)


def _pass_text(args: Mapping[str, Any], key: str, stage_text: str) -> str:
    """The pass's own prompt; blank takes the stage's, and ``[PROMPT]`` is replaced by it."""

    own = str(args.get(key) or "")
    return own.replace(_FILL_IN, stage_text) if own.strip() else stage_text


def _setting_problems(args: Mapping[str, Any]) -> list[str]:
    from src.image_backends.comfy_sdxl_profile import MAX_STEPS
    from src.pipeline.adetailer_contract import schema_issues
    from src.pipeline.face_pass_detector import DetectorUnavailable, load_specs

    problems = list(schema_issues(args))
    try:
        if args.get("ad_model") not in load_specs():
            problems.append(f"detector {args.get('ad_model')!r} needs Forge")
    except DetectorUnavailable as exc:
        problems.append(str(exc))
    if not args.get("ad_inpaint_only_masked", True):
        problems.append("redrawing with the whole picture as context needs Forge")
    if args.get("ad_x_offset") or args.get("ad_y_offset"):
        problems.append("a mask offset needs Forge")
    extra = sorted(key for key in args if key not in _CORE_KEYS and args[key] not in _OFF)
    problems.extend(f"{key} is unsupported" for key in extra)
    if args.get("ad_use_inpaint_width_height"):
        size = (args.get("ad_inpaint_width"), args.get("ad_inpaint_height"))
        if any(type(side) is not int or side <= 0 or side % 8 for side in size):
            problems.append(f"redraw size {size[0]}x{size[1]} is not a multiple of 8")
    steps, cfg, denoise = (
        args.get(key) for key in ("ad_steps", "ad_cfg_scale", "ad_denoising_strength")
    )
    if type(steps) is not int or not 1 <= steps <= MAX_STEPS:
        problems.append(f"steps {steps!r} must be a whole number from 1 to {MAX_STEPS}")
    for name, value, high in (("CFG", cfg, 100), ("denoise", denoise, 1)):
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= high:
            problems.append(f"{name} {value!r} must be a number from 0 to {high}")
    return problems


def plan_passes(
    prompts: PassPrompts,
    passes: PassArguments,
    *,
    model: Any,
    lora_resolver: Any = None,
    embedding_names: Iterable[str] = (),
    negative_embedding_names: Iterable[str] = (),
) -> tuple[PassPlan, ...]:
    """Every requested pass as ComfyUI will run it; refuses, naming each reason, what only Forge can do."""

    from src.image_backends.comfy_sdxl_profile import MAX_LORAS, SdxlComfyError, _enforce_fit
    from src.pipeline.stages.adetailer_request import normalize_scheduler

    config = prompts.config
    problems: list[str] = []
    try:
        if passes.requested and execution_mode(config) != LOCALIZED_ONLY:
            problems.append("a job made before the masks-only mode stays on Forge")
    except LocalizedRefinementError as exc:
        problems.append(str(exc))
    problems.extend(localized_refusals(passes.requested))
    resized = all((config.get(f"seed_resize_from_{side}") or 0) > 0 for side in "hw")
    if config.get("subseed_strength") or resized:
        # The variation node ignores the mask on a latent, so it would redraw the whole crop.
        problems.append("a variation seed cannot be combined with a mask; set the variation to 0")
    names, negative_names = tuple(embedding_names), tuple(negative_embedding_names)
    plans: list[PassPlan] = []
    for label, args in passes.requested:
        where = PASS_LABELS.get(label, label)
        found = _setting_problems(args)
        positive_text = _pass_text(args, "ad_prompt", prompts.positive)
        negative_text = _pass_text(args, "ad_negative_prompt", prompts.negative)
        for tag in ("[SEP]", "[SKIP]", _FILL_IN):
            if tag in positive_text or tag in negative_text:
                found.append(f"{tag} in its prompt needs Forge")
        try:
            own_scheduler = args.get("ad_scheduler")
            if own_scheduler == _SAME_SCHEDULER:
                # As in Forge's payload: the stage's scheduler, or none when that says "inherit" too.
                shared = normalize_scheduler(config.get("scheduler"))
                own_scheduler = None if shared == _SAME_SCHEDULER else shared
            sampling = map_sampling(args.get("ad_sampler"), own_scheduler)
            positive = translate_prompt(
                positive_text, embedding_names=names, what=f"{where} prompt"
            )
            negative = translate_prompt(
                negative_text, embedding_names=negative_names, what=f"{where} negative prompt"
            )
            _enforce_fit(positive_text, lora_resolver, model)
        except (ComfySdxlMappingError, SdxlComfyError) as exc:
            problems.extend(f"{where}: {problem}" for problem in (*found, str(exc)))
            continue
        if not positive.text.strip():
            found.append("the prompt has no text besides its LoRA tags")
        if negative.loras:
            found.append("the negative prompt carries a LoRA tag")
        if len(positive.loras) > MAX_LORAS:
            found.append(f"at most {MAX_LORAS} LoRAs are supported")
        if found:
            problems.extend(f"{where}: {problem}" for problem in found)
            continue
        plans.append(
            PassPlan(
                label=label,
                args=args,
                positive=positive.text,
                negative=negative.text,
                loras=positive.loras,
                sampling=sampling,
                steps=int(args["ad_steps"]),
                cfg=float(args["ad_cfg_scale"]),
                denoise=float(args["ad_denoising_strength"]),
            )
        )
    if problems:
        raise FacePassError(
            "The face and hand pass on the ComfyUI image backend cannot run this work: "
            + "; ".join(dict.fromkeys(problems))
            + ". Choose Forge as the image engine for it."
        )
    return tuple(plans)


def stage_texts(
    config: dict[str, Any], prompt: str | None, negative: str | None
) -> tuple[str, str]:
    """The stage's prompts as the Forge stage picks them: its own, else the job's."""

    from src.pipeline.adetailer_character_lora import stage_prompt

    for key in ("prompt", "negative_prompt"):
        value = config.pop(key, None)
        if value is not None:
            config[f"adetailer_{key}"] = value
    own = str(config.get("adetailer_prompt") or "").strip()
    own_negative = str(config.get("adetailer_negative_prompt") or "").strip()
    return stage_prompt(config, own, prompt), own_negative or str(negative or "")


def model_choice(model: Any, vae: Any) -> Any:
    from src.pipeline.stages.adetailer_request import ModelChoice

    return ModelChoice(
        requested_model=str(model or "") or None,
        requested_vae=str(vae or "") or None,
        request_local_pinning=True,
        legacy_safe_payload=False,
    )


def validate_face_pass(
    settings: Mapping[str, Any],
    *,
    prompt: str,
    negative_prompt: str,
    model: Any,
    lora_resolver: Any = None,
) -> None:
    """Admission of an adetailer stage before the job starts (pure): the checks the pass repeats when it runs.

    The prompt optimizer and stage policy have not run yet; what they change is checked again by the pass itself.
    """

    from src.pipeline.adetailer_character_lora import apply_to_face_pass
    from src.pipeline.stages.adetailer_request import (
        PassPrompts,
        build_pass_arguments,
        coerce_dimension,
    )

    config = dict(settings)
    main, negative = stage_texts(config, prompt, negative_prompt)
    config, positive = apply_to_face_pass(
        config, str(config.get("adetailer_prompt") or "") or main, main
    )
    prompts = PassPrompts(
        config=config,
        positive=positive,
        negative=negative,
        base_negative=negative,
        original_positive=positive,
        original_negative=negative,
        adaptive_refinement={},
        optimizer_result=None,
        optimizer_config=None,
        optimizer_analysis=None,
    )
    width, height = (coerce_dimension(config.get(side), 1024) for side in ("width", "height"))
    plan_passes(
        prompts,
        build_pass_arguments(prompts, model_choice(model, None), width, height),
        model=model,
        lora_resolver=lora_resolver,
    )


def require_detector_files(settings: Mapping[str, Any]) -> None:
    """The converted detector of every requested pass is on disk with its pinned SHA-256; refuses otherwise."""

    from src.pipeline.face_pass_detector import DetectorUnavailable, load_specs, read_verified_model

    wanted = []
    if settings.get("enable_face_pass", True):
        wanted.append(settings.get("adetailer_model") or "face_yolov8n.pt")
    if settings.get("enable_hands_pass", settings.get("ad_hands_enabled", False)):
        wanted.append(settings.get("adetailer_hands_model") or "hand_yolov8n.pt")
    try:
        specs = load_specs()
        for model in wanted:
            read_verified_model(specs[model])
    except KeyError as exc:
        raise FacePassError(f"ComfyUI has no detector for {exc}; this pass needs Forge") from exc
    except DetectorUnavailable as exc:
        raise FacePassError(str(exc)) from exc


#: Share of a mask that must turn black before the redraw counts as failed (the failures seen were 0.72 to 0.88).
BLACK_SHARE_ADDED = 0.3

# -- the loop -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Redraw:
    """One crop for the engine: ``mask`` is latent-sized, white where the crop is redrawn."""

    plan: PassPlan
    index: int
    seed: int
    image: Image.Image
    mask: Image.Image


@dataclass(slots=True)
class PassRun:
    """What the loop did: the companion-style evidence for ``verify_and_composite`` and the record per pass."""

    evidence: dict[str, Any]
    passes: list[dict[str, Any]] = field(default_factory=list)


def latent_mask(crop: Crop) -> Image.Image:
    """The crop's mask at latent size, black and white only (Forge rounds its latent mask the same way)."""

    size = (crop.mask.width // 8, crop.mask.height // 8)
    small = crop.mask.convert("L").resize(size, Image.Resampling.BICUBIC)
    return small.point(lambda value: 255 if value > 127 else 0)


def black_share(picture: Image.Image, mask: Image.Image) -> float:
    """The share of the masked pixels that is black (every channel 3 or less); 0 without a masked pixel."""

    import numpy as np

    inside = np.asarray(mask.convert("L").resize(picture.size, Image.Resampling.NEAREST)) > 127
    if not inside.any():
        return 0.0
    return float((np.asarray(picture.convert("RGB"))[inside].max(axis=1) <= 3).mean())


def turned_black(before: Image.Image, after: Image.Image, mask: Image.Image) -> bool:
    """A failed (NaN) redraw arrives as black pixels: true when much of the mask is black that was not black before."""

    return black_share(after, mask) - black_share(before, mask) >= BLACK_SHARE_ADDED


def _boxes_record(detections: Sequence[Any], size: tuple[int, int], args: Mapping[str, Any]) -> Any:
    from src.pipeline.face_pass_regions import select_boxes

    low, high = float(args.get("ad_mask_min_ratio", 0.0)), float(args.get("ad_mask_max_ratio", 1.0))
    boxes, scores = [item.box for item in detections], [item.score for item in detections]
    right_size = select_boxes(boxes, scores, size, min_ratio=low, max_ratio=high)
    kept = select_boxes(
        boxes,
        scores,
        size,
        method=args.get("ad_mask_filter_method", "Area"),
        k=int(args.get("ad_mask_k", 0)),
        min_ratio=low,
        max_ratio=high,
    )
    return [
        {
            "box": [round(value, 2) for value in item.box],
            "score": round(item.score, 4),
            "kept": index in kept,
            "reason": None
            if index in kept
            else ("beyond the number of masks to keep" if index in right_size else "area limits"),
        }
        for index, item in enumerate(detections)
    ]


def run_passes(
    original: Image.Image,
    plans: Sequence[PassPlan],
    *,
    seed: int,
    detect: Callable[[PassPlan, Image.Image], Sequence[Any]],
    redraw: Callable[[Redraw], tuple[Image.Image, dict[str, Any]]],
    check_cancelled: Callable[[str], None],
) -> PassRun:
    """Run each pass over its masks in turn; a later mask and a later pass work on the picture so far.

    ``detect`` and ``redraw`` are the only outside calls. Any exception leaves the caller without a result.
    """

    from src.pipeline.face_pass_regions import cut_crop, paste_back, plan_regions

    source = original.convert("RGB")
    current = source
    reported: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    for plan in plans:
        args = plan.args
        check_cancelled(f"Cancelled before the {PASS_LABELS.get(plan.label, plan.label)} looked")
        detections = list(detect(plan, current))
        regions = plan_regions(
            [item.box for item in detections],
            [item.score for item in detections],
            current.size,
            args,
        )
        masks: list[dict[str, Any]] = []
        for index, region in enumerate(regions):
            check_cancelled(f"Cancelled before {plan.label} mask {index + 1}")
            crop = cut_crop(
                current,
                region,
                blur=int(args.get("ad_mask_blur", 4)),
                padding=int(args.get("ad_inpaint_only_masked_padding", 32)),
            )
            job = Redraw(plan, index, (seed + index) % 2**32, crop.image, latent_mask(crop))
            redrawn, report = redraw(job)
            if turned_black(job.image, redrawn, job.mask):
                raise FacePassError(
                    f"ComfyUI returned a black {plan.label} redraw (mask {index + 1}), so nothing was published. "
                    "The checkpoint may be damaged; choose Forge as the image engine for this picture."
                )
            current = paste_back(current, redrawn, crop)
            masks.append(
                {
                    "crop_box": list(crop.box),
                    "redraw_size": list(region.redraw_size),
                    "seed": job.seed,
                    "start_step": plan.start_step,
                    "steps_run": plan.steps - plan.start_step,
                    **report,
                }
            )
        reported.append(
            {
                "label": plan.label,
                "model": args.get("ad_model"),
                "masks": [encode_png(region.mask) for region in regions],
                "mask_count": len(regions),
                "sampled_masks": len(regions),
            }
        )
        records.append(
            {
                "label": plan.label,
                "boxes": _boxes_record(detections, current.size, args),
                "steps": plan.steps,
                "cfg_scale": plan.cfg,
                "denoising_strength": plan.denoise,
                "comfy_sampler": plan.sampling.sampler,
                "comfy_scheduler": plan.sampling.scheduler,
                "approximations": list(plan.sampling.approximations),
                "masks": masks,
            }
        )
    sampled = any(entry["mask_count"] for entry in reported)
    return PassRun(
        evidence={
            "schema": SCHEMA,
            "companion_version": COMPANION_VERSION,
            "source": {
                "width": source.width,
                "height": source.height,
                "sha256": pixel_sha256(source),
            },
            "passes": reported,
            "sampled": sampled,
            "image": encode_png(current) if sampled else None,
        },
        passes=records,
    )


__all__ = [
    "COMPANION_VERSION",
    "FacePassError",
    "PassPlan",
    "PassRun",
    "Redraw",
    "black_share",
    "latent_mask",
    "model_choice",
    "plan_passes",
    "require_detector_files",
    "run_passes",
    "stage_texts",
    "turned_black",
    "validate_face_pass",
]
