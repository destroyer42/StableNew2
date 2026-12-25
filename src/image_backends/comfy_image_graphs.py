"""PR-IMG-COMFY-100: the frozen Comfy still-image graph catalog (pure; no I/O and no Comfy import).

Each graph is one immutable version of an API-format Comfy prompt. Only typed slots are substituted (prompt, seed,
width, height, the output filename prefix and, for structural profiles, verified loader names); every node, link and other value is fixed. Any change is a new
version. ``template_sha256`` hashes the canonical graph with neutral slot values, so a test can pin each version and
catch an accidental edit.

The graphs mirror the official Qwen-Image 2.1 templates with the prompt enhancer removed:
``image_qwen_image_2_1_t2i.json`` (shipped in the pinned managed Comfy's template package) and
``image_qwen_image_2_1_turbo_t2i.json`` (Comfy-Org/workflow_templates). This catalog is separate from the video
``WorkflowRegistry`` on purpose (PR-IMG-100 item 29).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V1,
    QWEN_IMAGE_20B_FP8_PROFILE_V2,
    QWEN_IMAGE_20B_FP8_PROFILE_V3,
    QWEN_IMAGE_20B_FP8_PROFILE_V4,
    QWEN_IMAGE_20B_FP8_PROFILE_V5,
    QWEN_IMAGE_20B_FP8_PROFILE_V6,
    QWEN_IMAGE_21_PROFILE_V1,
    QWEN_IMAGE_21_PROFILE_V2,
    QWEN_IMAGE_21_PROFILE_V3,
    QWEN_IMAGE_21_TURBO_PROFILE_V1,
    QWEN_IMAGE_21_TURBO_PROFILE_V2,
    QWEN_IMAGE_21_TURBO_PROFILE_V3,
    QwenImageProfile,
)
from src.image_backends.size_range import size_allowed

#: The node whose ``images`` output is the job's one generated image.
SAVE_NODE_ID = "9"
SDXL_VARIATION_NODE = "StableNewVariationKSampler"
SDXL_VARIATION_FILE = "stablenew_variation_noise.py"
#: The official Turbo sigma schedule (8 steps), verbatim from the template.
QWEN_IMAGE_21_TURBO_SIGMAS = (
    "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"
)


class ComfyImageGraphError(ValueError):
    """A graph request is outside the frozen graph's typed slots."""


@dataclass(frozen=True, slots=True)
class GraphSlots:
    prompt: str
    seed: int
    width: int
    height: int
    filename_prefix: str
    diffusion_model: str = ""
    vae: str = ""
    negative: str = ""
    #: A step count the profile admits; ``0`` takes the profile's own.
    steps: int = 0
    #: ``(Comfy lora file name, weight)`` pairs, chained in order (only the graphs of a profile that takes LoRAs).
    loras: tuple[tuple[str, float], ...] = ()


def _common_nodes(profile: QwenImageProfile, slots: GraphSlots) -> dict[str, dict[str, Any]]:
    return {
        "1": {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": profile.diffusion_model.filename, "weight_dtype": "default"},
        },
        "2": {
            "class_type": "QwenImage21Cache",
            "inputs": {"model": ["1", 0], "device": "auto", "dtype": "default"},
        },
        "3": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": profile.text_encoder.filename,
                "type": "qwen_image",
                "device": "default",
            },
        },
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": profile.vae.filename}},
        "5": {
            "class_type": "TextEncodeQwenImage21",
            "inputs": {
                "clip": ["3", 0],
                "prompt": slots.prompt,
                "negative_prompt": "",
                "resolution": 1024,
            },
        },
        "6": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": slots.width, "height": slots.height, "batch_size": 1},
        },
        SAVE_NODE_ID: {
            "class_type": "SaveImage",
            "inputs": {"images": ["8", 0], "filename_prefix": slots.filename_prefix},
        },
    }


def _qwen_image_21_t2i(slots: GraphSlots) -> dict[str, dict[str, Any]]:
    p = QWEN_IMAGE_21_PROFILE_V1
    nodes = _common_nodes(p, slots)
    nodes["7"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": ["2", 0],
            "positive": ["5", 0],
            "negative": ["5", 1],
            "latent_image": ["6", 0],
            "seed": slots.seed,
            "steps": p.steps,
            "cfg": p.cfg_scale,
            "sampler_name": p.sampler,
            "scheduler": p.scheduler,
            "denoise": 1.0,
        },
    }
    nodes["8"] = {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["4", 0]}}
    return nodes


def _qwen_image_21_turbo_t2i(slots: GraphSlots) -> dict[str, dict[str, Any]]:
    p = QWEN_IMAGE_21_TURBO_PROFILE_V1
    nodes = _common_nodes(p, slots)
    nodes["7"] = {"class_type": "RandomNoise", "inputs": {"noise_seed": slots.seed}}
    nodes["10"] = {"class_type": "KSamplerSelect", "inputs": {"sampler_name": p.sampler}}
    nodes["11"] = {"class_type": "ManualSigmas", "inputs": {"sigmas": QWEN_IMAGE_21_TURBO_SIGMAS}}
    nodes["12"] = {
        "class_type": "CFGGuider",
        "inputs": {
            "model": ["2", 0],
            "positive": ["5", 0],
            "negative": ["5", 1],
            "cfg": p.cfg_scale,
        },
    }
    nodes["13"] = {
        "class_type": "SamplerCustomAdvanced",
        "inputs": {
            "noise": ["7", 0],
            "guider": ["12", 0],
            "sampler": ["10", 0],
            "sigmas": ["11", 0],
            "latent_image": ["6", 0],
        },
    }
    nodes["8"] = {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["4", 0]}}
    return nodes


def _qwen_image_t2i_fp8(slots: GraphSlots) -> dict[str, dict[str, Any]]:
    return _fp8_nodes(QWEN_IMAGE_20B_FP8_PROFILE_V1, slots)


def _qwen_image_t2i_fp8_v11(slots: GraphSlots) -> dict[str, dict[str, Any]]:
    """Graph 1.1.0 (profile v2): the 1.0.0 nodes with the step count taken from the typed ``steps`` slot."""

    return _fp8_nodes(QWEN_IMAGE_20B_FP8_PROFILE_V2, slots)


def _qwen_image_t2i_fp8_v12(slots: GraphSlots) -> dict[str, dict[str, Any]]:
    """Graph 1.2.0 (profile v3): the 1.1.0 nodes; a graph is bound to its profile version, which adds two sizes."""

    return _fp8_nodes(QWEN_IMAGE_20B_FP8_PROFILE_V3, slots)


def _qwen_image_t2i_fp8_v13(slots: GraphSlots) -> dict[str, dict[str, Any]]:
    """Graph 1.3.0 (profile v4): the 1.1.0 nodes; v4 admits sizes beyond the listed ones."""

    return _fp8_nodes(QWEN_IMAGE_20B_FP8_PROFILE_V4, slots)


def _qwen_image_t2i_fp8_v15(slots: GraphSlots) -> dict[str, dict[str, Any]]:
    """Graph 1.5.0 (profile v6): v13's nodes; at the few-step count the step LoRA (node ``19``), its shift and CFG."""

    p = QWEN_IMAGE_20B_FP8_PROFILE_V6
    nodes = _fp8_nodes(p, slots)
    fast = p.fast_for(slots.steps)
    if fast is not None:
        nodes["19"] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": ["1", 0],
                "lora_name": fast.lora.filename,
                "strength_model": fast.lora_strength,
            },
        }
        nodes["2"]["inputs"].update(model=["19", 0], shift=fast.shift)
        nodes["7"]["inputs"]["cfg"] = fast.cfg_scale
    return nodes


def _with_loras(
    builder: Callable[[GraphSlots], dict[str, dict[str, Any]]],
) -> Callable[[GraphSlots], dict[str, dict[str, Any]]]:
    """``builder``'s nodes with a LoRA chain (``20+``) between the model loader and node ``2``; the same without one."""

    def build(slots: GraphSlots) -> dict[str, dict[str, Any]]:
        nodes = builder(slots)
        model: list[Any] = nodes["2"]["inputs"]["model"]
        for index, (lora_name, weight) in enumerate(slots.loras):
            node_id = str(20 + index)
            nodes[node_id] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {
                    "model": model,
                    "lora_name": lora_name,
                    "strength_model": float(weight),
                },
            }
            model = [node_id, 0]
        nodes["2"]["inputs"]["model"] = model
        return nodes

    return build


def _fp8_nodes(p: QwenImageProfile, slots: GraphSlots) -> dict[str, dict[str, Any]]:
    return {
        "1": {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": slots.diffusion_model or p.model_name,
                "weight_dtype": "fp8_e4m3fn",
            },
        },
        "2": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.1}},
        "3": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": p.text_encoder.filename,
                "type": "qwen_image",
                "device": "default",
            },
        },
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": slots.vae or p.vae.filename}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["3", 0], "text": slots.prompt}},
        "10": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["3", 0], "text": slots.negative},
        },
        "6": {
            "class_type": "EmptySD3LatentImage",
            "inputs": {"width": slots.width, "height": slots.height, "batch_size": 1},
        },
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["2", 0],
                "positive": ["5", 0],
                "negative": ["10", 0],
                "latent_image": ["6", 0],
                "seed": slots.seed,
                "steps": slots.steps or p.steps,
                "cfg": p.cfg_scale,
                "sampler_name": p.sampler,
                "scheduler": p.scheduler,
                "denoise": 1.0,
            },
        },
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["4", 0]}},
        SAVE_NODE_ID: {
            "class_type": "SaveImage",
            "inputs": {"images": ["8", 0], "filename_prefix": slots.filename_prefix},
        },
    }


@dataclass(frozen=True, slots=True)
class SdxlGraphSlots:
    """The typed slots of the SDXL graph (PR-IMG-COMFY-381). Every value is already validated and mapped."""

    checkpoint: str
    positive: str
    negative: str
    seed: int
    steps: int
    cfg: float
    sampler: str
    scheduler: str
    width: int
    height: int
    clip_skip: int
    #: ``(Comfy lora file name, weight)`` pairs, chained in order.
    loras: tuple[tuple[str, float], ...]
    #: A Comfy VAE file name, or ``""`` to decode with the checkpoint's own VAE.
    vae: str
    filename_prefix: str
    #: ``(subseed, strength, seed_resize_from_h, seed_resize_from_w)``; ``None`` is the plain ``KSampler``.
    variation: tuple[int, float, int, int] | None = None
    #: img2img only: the name ComfyUI stored the input picture under, and the first step of the schedule that runs.
    input_image: str = ""
    start_step: int = 0
    #: Masked img2img only (the face pass): the name of the latent-sized mask; white is redrawn, black kept.
    mask_image: str = ""


def sdxl_clip_layer(clip_skip: int) -> int:
    """``stop_at_clip_layer`` for an SDXL job; 1 and 2 are the same layer, as in Forge.

    SDXL is trained on the last layer but one. Many checkpoints carry a last layer nobody uses, and some store it as NaN:
    asking for it (-1) gives a black picture there and a wrong prompt everywhere else.
    """

    return -max(2, int(clip_skip))


def _sdxl_t2i(slots: SdxlGraphSlots) -> dict[str, dict[str, Any]]:
    """SDXL txt2img: checkpoint -> LoRA chain -> CLIP skip -> two prompts -> KSampler -> VAE decode -> save.

    Ported from the qualification graph (``tools/qualification/img_backend_qual_100/comfy_graphs.py``) so the comparison
    and production run the same node layout. Node ids are stable: ``1`` checkpoint, ``20+`` LoRAs, ``30`` VAE.
    """

    nodes: dict[str, dict[str, Any]] = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": slots.checkpoint}},
    }
    model: list[Any] = ["1", 0]
    clip: list[Any] = ["1", 1]
    for index, (lora_name, weight) in enumerate(slots.loras):
        node_id = str(20 + index)
        nodes[node_id] = {
            "class_type": "LoraLoader",
            "inputs": {
                "model": model,
                "clip": clip,
                "lora_name": lora_name,
                "strength_model": float(weight),
                "strength_clip": float(weight),
            },
        }
        model, clip = [node_id, 0], [node_id, 1]
    nodes["3"] = {
        "class_type": "CLIPSetLastLayer",
        "inputs": {"clip": clip, "stop_at_clip_layer": sdxl_clip_layer(slots.clip_skip)},
    }
    nodes["4"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": slots.positive, "clip": ["3", 0]},
    }
    nodes["5"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": slots.negative, "clip": ["3", 0]},
    }
    nodes["6"] = {
        "class_type": "EmptyLatentImage",
        "inputs": {"width": slots.width, "height": slots.height, "batch_size": 1},
    }
    nodes["7"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": model,
            "seed": slots.seed,
            "steps": slots.steps,
            "cfg": float(slots.cfg),
            "sampler_name": slots.sampler,
            "scheduler": slots.scheduler,
            "positive": ["4", 0],
            "negative": ["5", 0],
            "latent_image": ["6", 0],
            "denoise": 1.0,
        },
    }
    if slots.variation is not None:
        # StableNew's own node: ``KSampler``'s inputs plus the variation values; only the starting noise differs.
        subseed, strength, from_h, from_w = slots.variation
        nodes["7"]["class_type"] = SDXL_VARIATION_NODE
        nodes["7"]["inputs"].update(
            subseed=subseed,
            subseed_strength=float(strength),
            seed_resize_from_h=from_h,
            seed_resize_from_w=from_w,
        )
    vae: list[Any] = ["1", 2]
    if slots.vae:
        nodes["30"] = {"class_type": "VAELoader", "inputs": {"vae_name": slots.vae}}
        vae = ["30", 0]
    nodes["8"] = {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": vae}}
    nodes[SAVE_NODE_ID] = {
        "class_type": "SaveImage",
        "inputs": {"images": ["8", 0], "filename_prefix": slots.filename_prefix},
    }
    return nodes


def _sdxl_i2i(slots: SdxlGraphSlots) -> dict[str, dict[str, Any]]:
    """SDXL img2img: the txt2img nodes with ``40`` LoadImage -> ``6`` VAEEncode, run from ``start_step`` to the end.

    ``KSampler`` with ``denoise`` runs every step on a stretched schedule, so ``KSamplerAdvanced`` starts late instead.
    The variation node has no start step; the ``denoise`` below makes ComfyUI cut the same tail from the same schedule
    (it computes ``int(steps / denoise)`` steps and keeps the last ``steps``).
    """

    nodes = _sdxl_t2i(slots)
    vae = nodes["8"]["inputs"]["vae"]
    nodes["40"] = {"class_type": "LoadImage", "inputs": {"image": slots.input_image}}
    nodes["6"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["40", 0], "vae": vae}}
    inputs = nodes["7"]["inputs"]
    if slots.variation is not None:
        run = slots.steps - slots.start_step
        inputs.update(steps=run, denoise=run / (slots.steps + 0.5) if slots.start_step else 1.0)
        return nodes
    del inputs["denoise"]
    inputs["noise_seed"] = inputs.pop("seed")
    inputs.update(
        add_noise="enable",
        start_at_step=slots.start_step,
        end_at_step=10000,
        return_with_leftover_noise="disable",
    )
    nodes["7"]["class_type"] = "KSamplerAdvanced"
    return nodes


def _sdxl_i2i_masked(slots: SdxlGraphSlots) -> dict[str, dict[str, Any]]:
    """The redraw of one face or hand: img2img with ``41`` LoadImageMask -> ``42`` SetLatentNoiseMask on the latent."""

    nodes = _sdxl_i2i(slots)
    nodes["41"] = {
        "class_type": "LoadImageMask",
        "inputs": {"image": slots.mask_image, "channel": "red"},
    }
    nodes["42"] = {
        "class_type": "SetLatentNoiseMask",
        "inputs": {"samples": ["6", 0], "mask": ["41", 0]},
    }
    nodes["7"]["inputs"]["latent_image"] = ["42", 0]
    return nodes


def canonical_sha256(graph: dict[str, Any]) -> str:
    text = json.dumps(graph, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ComfyImageGraph:
    graph_id: str
    version: str
    profile: QwenImageProfile
    builder: Callable[[GraphSlots], dict[str, dict[str, Any]]]
    #: The ``CLIPLoader`` type the pinned runtime must offer.
    clip_type: str = "qwen_image"
    #: The runtime policy the backend applies after the job (the owned Comfy is stopped on every exit path).
    release_owned_runtime_after_job: bool = True

    def build(
        self,
        *,
        prompt: str,
        seed: int,
        width: int,
        height: int,
        filename_prefix: str,
        diffusion_model: str = "",
        vae: str = "",
        negative_prompt: str = "",
        steps: int | None = None,
        loras: tuple[tuple[str, float], ...] = (),
    ) -> dict[str, Any]:
        if len(loras) > self.profile.max_loras:
            raise ComfyImageGraphError(
                f"{self.profile.display_name} v{self.profile.version} takes at most {self.profile.max_loras} LoRAs"
            )
        if steps is not None and not self.profile.steps_allowed(steps):
            raise ComfyImageGraphError(
                f"{self.profile.display_name} steps {steps!r} are not a step count this version runs"
            )
        if negative_prompt.strip() and not self.profile.takes_negative(steps):
            raise ComfyImageGraphError(f"{self.profile.display_name} takes no negative prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ComfyImageGraphError(f"{self.profile.display_name} needs a non-empty prompt")
        if type(seed) is not int or not 0 <= seed < 2**32:
            raise ComfyImageGraphError(
                "seed must be resolved to an integer from 0 through 4294967295"
            )
        if not size_allowed(self.profile.geometries, self.profile.size_range, width, height):
            raise ComfyImageGraphError(f"size {width}x{height} is not one of the supported sizes")
        prefix = str(filename_prefix or "")
        if (
            not prefix
            or ".." in prefix.split("/")
            or prefix.startswith(("/", "\\"))
            or ":" in prefix
        ):
            raise ComfyImageGraphError("the output filename prefix must be a relative name")
        return self.builder(
            GraphSlots(
                prompt,
                seed,
                width,
                height,
                prefix,
                diffusion_model,
                vae,
                negative_prompt,
                steps or 0,
                tuple(loras),
            )
        )

    @property
    def required_node_classes(self) -> tuple[str, ...]:
        template = self._template()
        return tuple(sorted({str(node["class_type"]) for node in template.values()}))

    @property
    def template_sha256(self) -> str:
        return canonical_sha256(self._template())

    def _template(self) -> dict[str, Any]:
        width, height = self.profile.geometries[0]
        # One LoRA where the profile takes any, so the pinned template covers every node class the graph can contain.
        loras = (("<lora>", 1.0),) if self.profile.max_loras else ()
        return self.builder(GraphSlots("<prompt>", 0, width, height, "<prefix>", loras=loras))

    def reference(self) -> dict[str, str]:
        return {
            "graph_id": self.graph_id,
            "version": self.version,
            "template_sha256": self.template_sha256,
        }


def _valid_prefix(prefix: str) -> bool:
    return (
        bool(prefix)
        and ".." not in prefix.split("/")
        and not prefix.startswith(("/", "\\"))
        and ":" not in prefix
    )


@dataclass(frozen=True, slots=True)
class ComfySdxlGraph:
    """A frozen SDXL graph version (profile-free: the checkpoint is an operator choice, not a pinned asset)."""

    graph_id: str
    version: str
    builder: Callable[[SdxlGraphSlots], dict[str, dict[str, Any]]]
    #: The runtime policy the backend applies after the job (the owned Comfy is stopped on every exit path).
    release_owned_runtime_after_job: bool = True
    #: Whether this graph draws its noise with the variation node.
    varies: bool = False
    #: Whether this graph starts from an input picture.
    takes_image: bool = False
    #: Whether this graph redraws only the white part of a mask.
    masked: bool = False

    def build(self, slots: SdxlGraphSlots) -> dict[str, Any]:
        if not isinstance(slots.positive, str) or not slots.positive.strip():
            raise ComfyImageGraphError("SDXL needs a non-empty prompt")
        if type(slots.seed) is not int or not 0 <= slots.seed < 2**32:
            raise ComfyImageGraphError(
                "seed must be resolved to an integer from 0 through 4294967295"
            )
        if not _valid_prefix(str(slots.filename_prefix or "")):
            raise ComfyImageGraphError("the output filename prefix must be a relative name")
        if (slots.variation is not None) != self.varies:
            raise ComfyImageGraphError("the variation values do not belong to this graph")
        if bool(slots.input_image) != self.takes_image:
            raise ComfyImageGraphError("this graph and the input picture do not belong together")
        if bool(slots.mask_image) != self.masked:
            raise ComfyImageGraphError("this graph and the mask do not belong together")
        if type(slots.start_step) is not int or not 0 <= slots.start_step < slots.steps:
            raise ComfyImageGraphError("the start step must lie inside the schedule")
        if slots.start_step and not self.takes_image:
            raise ComfyImageGraphError("only img2img starts part-way through the schedule")
        return self.builder(slots)

    @property
    def required_node_classes(self) -> tuple[str, ...]:
        return tuple(sorted({str(node["class_type"]) for node in self._template().values()}))

    @property
    def template_sha256(self) -> str:
        return canonical_sha256(self._template())

    def _template(self) -> dict[str, Any]:
        # One LoRA and a VAE loader so the pinned template covers every node class the graph can contain.
        return self.builder(
            SdxlGraphSlots(
                "<checkpoint>", "<positive>", "<negative>", 0, 20, 7.0, "euler", "normal", 1024, 1024, 1,
                (("<lora>", 1.0),), "<vae>", "<prefix>", (0, 0.5, 0, 0) if self.varies else None,
                "<image>" if self.takes_image else "", 10 if self.takes_image else 0,
                "<mask>" if self.masked else "",
            )
        )  # fmt: skip

    def reference(self) -> dict[str, str]:
        return {
            "graph_id": self.graph_id,
            "version": self.version,
            "template_sha256": self.template_sha256,
        }


SDXL_T2I = ComfySdxlGraph("sdxl_t2i", "1.1.0", _sdxl_t2i)
SDXL_T2I_VARIATION = ComfySdxlGraph("sdxl_t2i_variation", "1.1.0", _sdxl_t2i, varies=True)
SDXL_I2I = ComfySdxlGraph("sdxl_i2i", "1.1.0", _sdxl_i2i, takes_image=True)
SDXL_I2I_VARIATION = ComfySdxlGraph(
    "sdxl_i2i_variation", "1.1.0", _sdxl_i2i, varies=True, takes_image=True
)
#: There is no masked graph with variation noise: the variation node ignores a latent's mask.
SDXL_I2I_MASKED = ComfySdxlGraph(
    "sdxl_i2i_masked", "1.1.0", _sdxl_i2i_masked, takes_image=True, masked=True
)

QWEN_IMAGE_21_T2I = ComfyImageGraph(
    "qwen_image_21_t2i", "1.0.0", QWEN_IMAGE_21_PROFILE_V1, _qwen_image_21_t2i
)
QWEN_IMAGE_21_TURBO_T2I = ComfyImageGraph(
    "qwen_image_21_turbo_t2i", "1.0.0", QWEN_IMAGE_21_TURBO_PROFILE_V1, _qwen_image_21_turbo_t2i
)
QWEN_IMAGE_20B_FP8_T2I = ComfyImageGraph(
    "qwen_image_20b_fp8_t2i", "1.0.0", QWEN_IMAGE_20B_FP8_PROFILE_V1, _qwen_image_t2i_fp8
)
QWEN_IMAGE_20B_FP8_T2I_V11 = ComfyImageGraph(
    "qwen_image_20b_fp8_t2i", "1.1.0", QWEN_IMAGE_20B_FP8_PROFILE_V2, _qwen_image_t2i_fp8_v11
)
QWEN_IMAGE_20B_FP8_T2I_V12 = ComfyImageGraph(
    "qwen_image_20b_fp8_t2i", "1.2.0", QWEN_IMAGE_20B_FP8_PROFILE_V3, _qwen_image_t2i_fp8_v12
)
# The 2.1 builders read the v1 profile's values, which v2 keeps unchanged.
QWEN_IMAGE_21_T2I_V11 = ComfyImageGraph(
    "qwen_image_21_t2i", "1.1.0", QWEN_IMAGE_21_PROFILE_V2, _qwen_image_21_t2i
)
QWEN_IMAGE_21_TURBO_T2I_V11 = ComfyImageGraph(
    "qwen_image_21_turbo_t2i", "1.1.0", QWEN_IMAGE_21_TURBO_PROFILE_V2, _qwen_image_21_turbo_t2i
)
QWEN_IMAGE_20B_FP8_T2I_V13 = ComfyImageGraph(
    "qwen_image_20b_fp8_t2i", "1.3.0", QWEN_IMAGE_20B_FP8_PROFILE_V4, _qwen_image_t2i_fp8_v13
)
# IMG-LORA-FAMILIES 2: the same nodes plus the LoRA chain. The 20B builder reads v4's values, which v5 keeps unchanged.
QWEN_IMAGE_21_T2I_V12 = ComfyImageGraph(
    "qwen_image_21_t2i", "1.2.0", QWEN_IMAGE_21_PROFILE_V3, _with_loras(_qwen_image_21_t2i)
)
QWEN_IMAGE_21_TURBO_T2I_V12 = ComfyImageGraph(
    "qwen_image_21_turbo_t2i",
    "1.2.0",
    QWEN_IMAGE_21_TURBO_PROFILE_V3,
    _with_loras(_qwen_image_21_turbo_t2i),
)
QWEN_IMAGE_20B_FP8_T2I_V14 = ComfyImageGraph(
    "qwen_image_20b_fp8_t2i",
    "1.4.0",
    QWEN_IMAGE_20B_FP8_PROFILE_V5,
    _with_loras(_qwen_image_t2i_fp8_v13),
)
# QWEN20-LIGHTNING-DEFAULT: the 8-step recipe, and v5's graph node for node at every other step count.
QWEN_IMAGE_20B_FP8_T2I_V15 = ComfyImageGraph(
    "qwen_image_20b_fp8_t2i",
    "1.5.0",
    QWEN_IMAGE_20B_FP8_PROFILE_V6,
    _with_loras(_qwen_image_t2i_fp8_v15),
)
_GRAPHS = {
    (g.graph_id, g.version): g
    for g in (
        QWEN_IMAGE_21_T2I,
        QWEN_IMAGE_21_TURBO_T2I,
        QWEN_IMAGE_20B_FP8_T2I,
        QWEN_IMAGE_20B_FP8_T2I_V11,
        QWEN_IMAGE_20B_FP8_T2I_V12,
        QWEN_IMAGE_21_T2I_V11,
        QWEN_IMAGE_21_TURBO_T2I_V11,
        QWEN_IMAGE_20B_FP8_T2I_V13,
        QWEN_IMAGE_21_T2I_V12,
        QWEN_IMAGE_21_TURBO_T2I_V12,
        QWEN_IMAGE_20B_FP8_T2I_V14,
        QWEN_IMAGE_20B_FP8_T2I_V15,
    )
}


def graph_for_profile(profile: QwenImageProfile) -> ComfyImageGraph:
    graph = _GRAPHS.get((profile.graph_id, profile.graph_version))
    if graph is None or graph.profile is not profile:
        raise ComfyImageGraphError(
            f"No frozen graph {profile.graph_id} v{profile.graph_version} for {profile.display_name}"
        )
    return graph


__all__ = [
    "QWEN_IMAGE_20B_FP8_T2I",
    "QWEN_IMAGE_20B_FP8_T2I_V11",
    "QWEN_IMAGE_20B_FP8_T2I_V12",
    "QWEN_IMAGE_20B_FP8_T2I_V13",
    "QWEN_IMAGE_20B_FP8_T2I_V14",
    "QWEN_IMAGE_20B_FP8_T2I_V15",
    "QWEN_IMAGE_21_T2I",
    "QWEN_IMAGE_21_T2I_V11",
    "QWEN_IMAGE_21_T2I_V12",
    "QWEN_IMAGE_21_TURBO_SIGMAS",
    "QWEN_IMAGE_21_TURBO_T2I",
    "QWEN_IMAGE_21_TURBO_T2I_V11",
    "QWEN_IMAGE_21_TURBO_T2I_V12",
    "SAVE_NODE_ID",
    "SDXL_I2I",
    "SDXL_I2I_MASKED",
    "SDXL_I2I_VARIATION",
    "SDXL_T2I",
    "SDXL_T2I_VARIATION",
    "SDXL_VARIATION_FILE",
    "SDXL_VARIATION_NODE",
    "ComfyImageGraph",
    "ComfyImageGraphError",
    "ComfySdxlGraph",
    "GraphSlots",
    "SdxlGraphSlots",
    "canonical_sha256",
    "graph_for_profile",
]
