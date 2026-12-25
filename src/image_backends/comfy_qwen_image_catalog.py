"""The published Qwen-Image (Comfy) profile versions: immutable values only, moved here from ``comfy_qwen_image_profile``.

A stored job names one of these versions, so a published one is never edited; a change is a new version. This module does no
I/O, GPU, model or runtime work.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from src.image_backends.comfy_qwen_image_assets import (
    QWEN_IMAGE_FAMILY,
    QWEN_IMAGE_LICENCE,
    QWEN_IMAGE_REPO_ID,
    QWEN_IMAGE_REVISION,
    ComfyModelAsset,
    QwenImageResources,
)
from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
from src.image_backends.size_range import SizeRange

_TEXT_ENCODER = ComfyModelAsset(
    "text_encoder",
    "text_encoders",
    "qwen3vl_8b_int8_convrot.safetensors",
    9_350_798_360,
    "8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f",
)
_VAE = ComfyModelAsset(
    "vae",
    "vae",
    "qwen_image_2.1_vae_bf16.safetensors",
    675_509_688,
    "bb21f7473051e1ac368515dd3f2e15cd44d7a11748ee8823e1ddca3e4876b7c9",
)
#: Half of the official 4 MP aspect table: the templates' 1-megapixel class, every side a multiple of 16.
_GEOMETRIES: tuple[tuple[int, int], ...] = (
    (1024, 1024),
    (1200, 896),
    (896, 1200),
    (1264, 848),
    (848, 1264),
    (1376, 768),
    (768, 1376),
)


@dataclass(frozen=True, slots=True)
class QwenFastRecipe:
    """The few-step recipe a profile runs at exactly one step count: its own CFG, shift and pinned step LoRA."""

    steps: int
    cfg_scale: float
    shift: float
    lora: ComfyModelAsset
    lora_strength: float
    #: The step count that runs without the step LoRA; named when its file is missing.
    steps_without: int

    @property
    def negative_note(self) -> str:
        """What every place says about the negative prompt at this step count."""

        return (
            f"Negative words are not used at {self.steps} steps; "
            f"{self.steps_without} steps uses them."
        )


@dataclass(frozen=True, slots=True)
class QwenImageProfile:
    profile_id: str
    display_name: str
    #: The pinned diffusion asset, or the published example name for a structural profile.
    diffusion_model: ComfyModelAsset
    #: The frozen graph (``comfy_image_graphs``) this profile runs.
    graph_id: str
    graph_version: str
    steps: int
    sampler: str
    scheduler: str
    cfg_scale: float = 1.0
    version: int = 1
    family: str = QWEN_IMAGE_FAMILY
    backend_id: str = COMFY_IMAGE_BACKEND_ID
    repo_id: str = QWEN_IMAGE_REPO_ID
    revision: str = QWEN_IMAGE_REVISION
    licence: str = QWEN_IMAGE_LICENCE
    text_encoder: ComfyModelAsset = _TEXT_ENCODER
    vae: ComfyModelAsset = _VAE
    geometries: tuple[tuple[int, int], ...] = _GEOMETRIES
    max_images: int = 1
    modes: tuple[str, ...] = ("txt2img",)
    max_loras: int = 0
    resources: QwenImageResources = QwenImageResources()
    structural_transformer: bool = False
    #: Inclusive ``(low, high)`` step counts the operator may choose; ``None`` keeps ``steps`` fixed.
    steps_range: tuple[int, int] | None = None
    #: Sizes admitted beyond ``geometries``; ``None`` keeps the listed sizes only.
    size_range: SizeRange | None = None
    #: The step count with its own recipe. CFG, shift and the step LoRA follow the steps; nobody sets them.
    fast: QwenFastRecipe | None = None

    @property
    def model_name(self) -> str:
        return self.diffusion_model.filename

    @property
    def supports_negative_prompt(self) -> bool:
        """The negative branch is only sampled above cfg 1.

        The Qwen-Image 20B model card passes ``negative_prompt`` with ``true_cfg_scale=4.0``
        (https://huggingface.co/Qwen/Qwen-Image), and diffusers' ``QwenImagePipeline`` applies it whenever that scale is
        above 1. The 2.1 profiles run at cfg 1.
        """
        return self.cfg_scale > 1

    def fast_for(self, steps: Any) -> QwenFastRecipe | None:
        """The few-step recipe when ``steps`` (``None``/``0``: the default count) runs it."""

        fast = self.fast
        return fast if fast is not None and (steps or self.steps) == fast.steps else None

    def cfg_for(self, steps: Any) -> float:
        fast = self.fast_for(steps)
        return self.cfg_scale if fast is None else fast.cfg_scale

    def takes_negative(self, steps: Any) -> bool:
        return self.cfg_for(steps) > 1

    def resolved_steps(self, config: Mapping[str, Any]) -> int:
        """The one step count a configuration runs: the txt2img stage's, else the flat one, else the default."""

        stage = config.get("txt2img")
        for section in (stage, config):
            if isinstance(section, Mapping) and section.get("steps") is not None:
                return section["steps"] if self.steps_allowed(section["steps"]) else self.steps
        return self.steps

    @property
    def selectable_steps(self) -> bool:
        return self.steps_range is not None

    def steps_allowed(self, steps: Any) -> bool:
        """Whether ``steps`` is a step count this version runs (a real ``int``; never a bool or a float)."""

        if type(steps) is not int:
            return False
        if self.fast is not None and steps == self.fast.steps:
            return True
        if self.steps_range is None:
            return steps == self.steps
        return self.steps_range[0] <= steps <= self.steps_range[1]

    @property
    def assets(self) -> tuple[ComfyModelAsset, ...]:
        return (self.diffusion_model, self.text_encoder, self.vae)

    def reference(self) -> dict[str, Any]:
        return {"id": self.profile_id, "version": self.version}


QWEN_IMAGE_21_PROFILE_V1 = QwenImageProfile(
    profile_id="qwen_image_21_int8_comfy",
    display_name="Qwen-Image 2.1 int8 (Comfy)",
    diffusion_model=ComfyModelAsset(
        "diffusion_model",
        "diffusion_models",
        "qwen_image_2.1_int8_convrot.safetensors",
        7_256_783_064,
        "cb74113cb03faecd79611b01fd7fd642f0aa60d6f0b95086abee214d75eaa57d",
    ),
    graph_id="qwen_image_21_t2i",
    graph_version="1.0.0",
    steps=25,
    sampler="euler",
    scheduler="simple",
)
QWEN_IMAGE_21_TURBO_PROFILE_V1 = QwenImageProfile(
    profile_id="qwen_image_21_turbo_int8_comfy",
    display_name="Qwen-Image 2.1 Turbo int8 (Comfy)",
    diffusion_model=ComfyModelAsset(
        "diffusion_model",
        "diffusion_models",
        "qwen_image_2.1_turbo_int8_convrot.safetensors",
        7_256_787_829,
        "8144a0182964aa8403ad6dbc011db837304167d235161b9aabaa8532e967314c",
    ),
    graph_id="qwen_image_21_turbo_t2i",
    graph_version="1.0.0",
    steps=8,
    sampler="euler",
    scheduler="Turbo manual sigmas (8 steps)",
)
#: Sides ComfyUI produces exactly as asked (a multiple of 16). The upper bound is the longest side the 2.1 card lists
#: for its larger output class; nothing above the listed sizes was measured here.
QWEN_IMAGE_SIZE_RANGE = SizeRange(stride=16, min_side=256, max_side=2752)
#: v2 of both 2.1 profiles (2026-12-07, LIMITS-IMAGE Q1): sizes above the 1-megapixel list run with a Preview warning.
#: Same nodes as v1 as graph 1.1.0 (a graph is bound to one profile version). v1 is never edited.
QWEN_IMAGE_21_PROFILE_V2 = replace(
    QWEN_IMAGE_21_PROFILE_V1, version=2, graph_version="1.1.0", size_range=QWEN_IMAGE_SIZE_RANGE
)
QWEN_IMAGE_21_TURBO_PROFILE_V2 = replace(
    QWEN_IMAGE_21_TURBO_PROFILE_V1,
    version=2,
    graph_version="1.1.0",
    size_range=QWEN_IMAGE_SIZE_RANGE,
)
#: IMG-LORA-FAMILIES 2: the newest version of each profile adds LoRAs (``comfy_qwen_image_lora``). ComfyUI chains any
#: number; three is StableNew's bound, not the model's. Not run on the GPU yet. Earlier versions keep refusing LoRAs.
QWEN_IMAGE_MAX_LORAS = 3
QWEN_IMAGE_21_PROFILE_V3 = replace(
    QWEN_IMAGE_21_PROFILE_V2, version=3, graph_version="1.2.0", max_loras=QWEN_IMAGE_MAX_LORAS
)
QWEN_IMAGE_21_TURBO_PROFILE_V3 = replace(
    QWEN_IMAGE_21_TURBO_PROFILE_V2,
    version=3,
    graph_version="1.2.0",
    max_loras=QWEN_IMAGE_MAX_LORAS,
)
#: What fresh work on a 2.1 transformer freezes.
QWEN_IMAGE_PROFILES: tuple[QwenImageProfile, ...] = (
    QWEN_IMAGE_21_PROFILE_V3,
    QWEN_IMAGE_21_TURBO_PROFILE_V3,
)
QWEN_IMAGE_20B_FP8_PROFILE_V1 = QwenImageProfile(
    profile_id="qwen_image_20b_fp8",
    display_name="Qwen-Image 20B FP8 (Comfy)",
    diffusion_model=ComfyModelAsset(
        "diffusion_model",
        "diffusion_models",
        "qwen_image_fp8_e4m3fn.safetensors",
        0,
        "",
    ),
    graph_id="qwen_image_20b_fp8_t2i",
    graph_version="1.0.0",
    steps=20,
    sampler="euler",
    scheduler="simple",
    cfg_scale=4.0,
    repo_id="Comfy-Org/Qwen-Image",
    revision="25608066f9bf5cdc28020836ce9549587053f346",
    licence="Apache-2.0",
    text_encoder=ComfyModelAsset(
        "text_encoder",
        "text_encoders",
        "qwen_2.5_vl_7b_fp8_scaled.safetensors",
        9_384_670_680,
        "cb5636d852a0ea6a9075ab1bef496c0db7aef13c02350571e388aea959c5c0b4",
    ),
    vae=ComfyModelAsset(
        "vae",
        "vae",
        "qwen_image_vae.safetensors",
        253_806_246,
        "a70580f0213e67967ee9c95f05bb400e8fb08307e017a924bf3441223e023d1f",
    ),
    resources=QwenImageResources(min_free_vram_bytes=11 * 1024**3, min_free_ram_bytes=28 * 1024**3),
    structural_transformer=True,
)
#: The card's own sizes (https://huggingface.co/Qwen/Qwen-Image, read 2026-12-05): 1:1, 16:9, 9:16 and 3:2, 2:3, each
#: with both sides a multiple of 16 (ComfyUI floors a latent side to a multiple of 8 and the pipeline packs 2x2 latent
#: patches, so only such sizes come out exactly as asked). The card's 4:3 and 3:4 sizes (1472x1140, 1140x1472) are not
#: a multiple of 16 and would come out 1472x1136: v2 does not admit them, v3 admits 1472x1136 and 1136x1472. v2 admits
#: these five first (the default is the first, 1328x1328), then the 1-megapixel set v1 had, so a size v1 ran still runs.
_QWEN_20B_CARD_GEOMETRIES: tuple[tuple[int, int], ...] = (
    (1328, 1328),
    (1664, 928),
    (928, 1664),
    (1584, 1056),
    (1056, 1584),
)
#: v2 (2026-12-05, LIM-QWEN): v1 plus the card's own sizes, a negative prompt (v1 already sends one at cfg 4) and a
#: selectable step count. The card's example runs 50 steps and the ComfyUI template 20 (the default, kept); the range
#: is a proposal, no step count was measured. v1 is never edited, so stored jobs replay unchanged.
QWEN_IMAGE_20B_FP8_PROFILE_V2 = replace(
    QWEN_IMAGE_20B_FP8_PROFILE_V1,
    version=2,
    graph_version="1.1.0",
    geometries=(*_QWEN_20B_CARD_GEOMETRIES, *_GEOMETRIES),
    steps_range=(10, 50),
)
#: The card's 4:3 and 3:4 sizes (1472x1140, 1140x1472) rounded down to multiples of 16, the sizes the reference
#: pipeline really produces from them. Admitted by v3 (owner decision 2026-12-05).
_QWEN_20B_FOUR_THREE_GEOMETRIES: tuple[tuple[int, int], ...] = (
    (1472, 1136),
    (1136, 1472),
)
#: v3 (2026-12-05, LIM-QWEN owner decision 1): v2 plus 1472x1136 and 1136x1472, listed after the card's own sizes so
#: the default stays 1328x1328. Same steps range, negative prompt and nodes as v2, so the graph is the 1.1.0 nodes as
#: graph 1.2.0 (a graph is bound to one profile version and checks that profile's sizes). v1 and v2 are never edited.
QWEN_IMAGE_20B_FP8_PROFILE_V3 = replace(
    QWEN_IMAGE_20B_FP8_PROFILE_V2,
    version=3,
    graph_version="1.2.0",
    geometries=(*_QWEN_20B_CARD_GEOMETRIES, *_QWEN_20B_FOUR_THREE_GEOMETRIES, *_GEOMETRIES),
)
#: v4 (2026-12-07, LIMITS-IMAGE Q1): v3 plus any size in ``QWEN_IMAGE_SIZE_RANGE``, with a Preview warning above the
#: listed sizes. The same nodes as graph 1.3.0. v1-v3 are never edited.
QWEN_IMAGE_20B_FP8_PROFILE_V4 = replace(
    QWEN_IMAGE_20B_FP8_PROFILE_V3,
    version=4,
    graph_version="1.3.0",
    size_range=QWEN_IMAGE_SIZE_RANGE,
)
QWEN_IMAGE_20B_FP8_PROFILE_V5 = replace(
    QWEN_IMAGE_20B_FP8_PROFILE_V4,
    version=5,
    graph_version="1.4.0",
    max_loras=QWEN_IMAGE_MAX_LORAS,
)
#: The 8-step Lightning LoRA (lightx2v/Qwen-Image-Lightning, Apache 2.0), at the revision whose file was rated.
QWEN_IMAGE_LIGHTNING_REPO_ID = "lightx2v/Qwen-Image-Lightning"
QWEN_IMAGE_LIGHTNING_REVISION = "d468c534b360e0754c6bf9e38ed49e1e09cd2e2a"
QWEN_IMAGE_LIGHTNING_8_STEP = QwenFastRecipe(
    steps=8,
    cfg_scale=1.0,
    shift=3.0,
    lora=ComfyModelAsset(
        "step_lora",
        "loras",
        "Qwen-Image-Lightning-8steps-V2.0-bf16.safetensors",
        849_608_296,
        "5bdbf69912280a9944be9b3aacd8db0cfbb429fcbd66c994d7b38b5a37e357ee",
    ),
    lora_strength=1.0,
    steps_without=20,
)
#: v6 (2026-12-24, QWEN20-LIGHTNING-DEFAULT): 8 steps with the Lightning LoRA at CFG 1 is the default. Rated blind on 8
#: prompts with the same seeds against 20 steps: better on 3, worse on 1, the same on 4; 18.9 s against 90.7 s a picture.
#: Only 1328x1328 and no other LoRA was tested. 10 to 50 steps make v5's graph. v1-v5 are never edited.
QWEN_IMAGE_20B_FP8_PROFILE_V6 = replace(
    QWEN_IMAGE_20B_FP8_PROFILE_V5,
    version=6,
    graph_version="1.5.0",
    steps=8,
    fast=QWEN_IMAGE_LIGHTNING_8_STEP,
)
#: Every published version of the 20B profile; the last one is what fresh work on a 20B transformer freezes.
QWEN_IMAGE_20B_FP8_PROFILES: tuple[QwenImageProfile, ...] = (
    QWEN_IMAGE_20B_FP8_PROFILE_V1,
    QWEN_IMAGE_20B_FP8_PROFILE_V2,
    QWEN_IMAGE_20B_FP8_PROFILE_V3,
    QWEN_IMAGE_20B_FP8_PROFILE_V4,
    QWEN_IMAGE_20B_FP8_PROFILE_V5,
    QWEN_IMAGE_20B_FP8_PROFILE_V6,
)
LATEST_QWEN_IMAGE_20B_FP8_PROFILE = QWEN_IMAGE_20B_FP8_PROFILES[-1]
QWEN_IMAGE_PUBLISHED: tuple[QwenImageProfile, ...] = (
    QWEN_IMAGE_21_PROFILE_V1,
    QWEN_IMAGE_21_TURBO_PROFILE_V1,
    QWEN_IMAGE_21_PROFILE_V2,
    QWEN_IMAGE_21_TURBO_PROFILE_V2,
    *QWEN_IMAGE_PROFILES,
    *QWEN_IMAGE_20B_FP8_PROFILES,
)
