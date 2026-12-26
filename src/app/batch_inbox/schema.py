"""The ``stablenew.batch-inbox.v1`` format: its bounds, key sets and the typed result of a valid file.

``batch_inbox_v1.schema.json`` beside this module states the same shape for writers. The validator is the authority:
JSON Schema cannot express the path, file-name, digest or cross-field rules.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.utils import shared_ranges as ranges

SCHEMA = "stablenew.batch-inbox.v1"
BATCH_SUFFIX = ".batch.json"
JSON_SCHEMA_PATH = Path(__file__).with_name("batch_inbox_v1.schema.json")

MAX_FILE_BYTES = 1024 * 1024
#: OD-4: intents per file (the queue window and the long-job tap belong to admission, slice IG-3).
MAX_INTENTS = 250

#: Prompt bounds as REVIEW_GATEWAY section 16.
MAX_PROMPT = ranges.MAX_PROMPT
MAX_NEGATIVE_PROMPT = ranges.MAX_NEGATIVE_PROMPT
MAX_LABEL = 120
MAX_REASON = 500
MAX_REFERENCE = 200
MAX_CAPABILITY = 120
MAX_RECIPE_NAME = 120
MAX_PATH = 1024
MAX_SOURCES = 8
MAX_ANCHORS = 8
MAX_WARNINGS = 32
MAX_FILTER_IDS = 250

BATCH_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
CATALOG_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
VERSION_PATTERN = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
DIGEST_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")
WARNING_CODE_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,63}")
#: Eval case and arm ids, as ``video_eval_suite`` defines them.
EVAL_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
#: A named choice on a form (motion profile, camera preset): no path separators, no URL.
CHOICE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}")

AUTHORIZATION_KINDS = ("standing_idle_gpu", "owner_plan")
OWNER_PLAN = "owner_plan"
REVIEW_KINDS = ("rating", "outputs")
SITTING_KINDS = ("pairs", "scores")

INTENT_EVAL_SUITE_RUN = "eval_suite_run"
INTENT_VIDEO_WORKFLOW = "video_workflow"
INTENT_IMAGE_RECIPE = "image_recipe"

#: The blocks an ``image_recipe`` may carry, at most one of them. ``mask`` and ``outpaint`` need ``source`` and take its
#: size; ``controlnet`` is txt2img, so it takes no ``source``.
IMAGE_EDIT_KEYS = ("mask", "outpaint", "controlnet")
MASK_KEYS = (("path",), ("denoise", "blur", "padding"))
OUTPAINT_KEYS = ((), ("left", "right", "top", "bottom", "denoise", "blur"))
CONTROLNET_KEYS = (("modality", "model", "map"), ("weight", "guidance_start", "guidance_end"))
#: The limits of ``MaskEditSettings`` and ``OutpaintSettings``; a test keeps them equal.
MIN_DENOISE, MAX_DENOISE = ranges.MIN_EDIT_DENOISE, ranges.MAX_EDIT_DENOISE
MAX_MASK_BLUR = ranges.MAX_MASK_BLUR
MAX_MASK_PADDING = ranges.MAX_MASK_PADDING
#: One side grows by a multiple of 8 (the latent grid), at most this much.
OUTPAINT_STEP, MAX_OUTPAINT = 8, ranges.MAX_OUTPAINT_SIDE
#: Maps a person or a tool prepared: the map is sent as it is, no preprocessor runs.
CONTROLNET_MODALITIES = ("canny", "depth", "openpose")
MIN_CONTROLNET_WEIGHT = ranges.MIN_CONTROLNET_WEIGHT
MAX_CONTROLNET_WEIGHT = ranges.MAX_CONTROLNET_WEIGHT
MAX_CONTROLNET_MODEL = 200

#: ``(required, optional)`` keys. Anything else is refused by name.
HEADER_KEYS = (
    ("schema", "batch_id", "label", "reason", "created_by", "authorization", "review", "intents"),
    ("plan_digest", "accepted_warnings", "supports", "capability"),
)
AUTHORIZATION_KEYS = (("kind", "reference"), ())
REVIEW_KEYS = (("kind",), ("sitting",))
INTENT_KEYS: Mapping[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    INTENT_EVAL_SUITE_RUN: (("kind", "suite", "suite_digest"), ("cases", "arms")),
    INTENT_VIDEO_WORKFLOW: (("kind", "workflow", "version"), ("fields", "sources")),
    INTENT_IMAGE_RECIPE: (
        ("kind", "recipe", "revision", "prompt"),
        ("negative_prompt", "seed", "face_pass", "width", "height", "source", *IMAGE_EDIT_KEYS),
    ),
}
#: The closed ``video_workflow`` form fields. Files are named only by ``sources`` and the ``*_path(s)`` fields, which
#: pass the same path rules. Nothing here can set priority, an output route, an opt-in or a licence confirmation.
VIDEO_FIELD_KEYS = (
    "prompt",
    "negative_prompt",
    "seed",
    "frames",
    "motion_profile",
    "camera_preset",
    "camera_strength",
    "smooth",
    "loras",
    "seedvr2",
    "end_anchor_path",
    "mid_anchor_paths",
    "pose_video_path",
    "driver_length_mode",
    "driver_lead_in_s",
    "continue_from",
)

#: The finished clip to continue (``continuation.py``). Such an entry takes no ``sources`` and only these fields.
CONTINUE_FIELD = "continue_from"
CONTINUE_FIELD_KEYS = (
    CONTINUE_FIELD,
    "prompt",
    "negative_prompt",
    "seed",
    "frames",
    "smooth",
    "loras",
)

#: ``loras``: pinned Wan A14B helper LoRAs, one slot each. LTX-2.5's LoRA slot is not here: the inbox cannot set it. The limits repeat ``wan_helper_loras``'s; a test keeps them equal.
LORA_HELPER_KEYS = (("helper",), ("high", "low"))
MAX_HELPER_SLOTS = 2
HELPER_STRENGTH_MIN, HELPER_STRENGTH_MAX = 0.2, 1.0
HELPER_COMBINED_MAX = 1.5
#: ``seedvr2``: the upscale is fixed at 2x (``seedvr2_upscale.UPSCALE_SCALE``); ``factor`` can only say so.
SEEDVR2_KEYS = ((), ("enabled", "factor"))
SEEDVR2_FACTOR = 2
#: ``smooth`` as an object: the method and the frame multiplier (RIFE or FILM; ``rife_runtime.SUPPORTED_RIFE_MULTIPLIERS``).
SMOOTH_KEYS = ((), ("method", "factor"))
SMOOTH_METHODS = ("rife", "film")
SMOOTH_FACTORS = (2, 4)

MAX_VIDEO_SEED = ranges.MAX_VIDEO_SEED
MAX_IMAGE_SEED = ranges.MAX_IMAGE_SEED
MAX_FRAMES = 10_000
MIN_SIDE, MAX_SIDE = 64, 8192
MAX_REVISION = 1_000_000
MAX_LEAD_IN_S = 600


@dataclass(frozen=True)
class Authorization:
    kind: str
    reference: str


@dataclass(frozen=True)
class Review:
    kind: str
    sitting: str = ""


@dataclass(frozen=True)
class EvalSuiteRunIntent:
    """``suite`` is the resolved path. The paths *inside* the suite file are the planner's to check (slice IG-3)."""

    suite: str
    suite_digest: str
    cases: tuple[str, ...] = ()
    arms: tuple[str, ...] = ()
    kind: str = INTENT_EVAL_SUITE_RUN


@dataclass(frozen=True)
class VideoWorkflowIntent:
    """``sources`` and the path fields hold resolved paths."""

    workflow: str
    version: str
    fields: Mapping[str, Any] = field(default_factory=dict)
    sources: tuple[str, ...] = ()
    kind: str = INTENT_VIDEO_WORKFLOW


@dataclass(frozen=True)
class MaskEdit:
    """``path``: a grayscale PNG as large as the source; white changes, black is kept."""

    path: str
    denoise: float = 0.45
    blur: int = 4
    padding: int = 32


@dataclass(frozen=True)
class OutpaintEdit:
    left: int = 0
    right: int = 0
    top: int = 0
    bottom: int = 0
    denoise: float = 0.85
    blur: int = 8


@dataclass(frozen=True)
class ControlNetUnit:
    modality: str
    model: str
    map: str
    weight: float = 1.0
    guidance_start: float = 0.0
    guidance_end: float = 1.0


@dataclass(frozen=True)
class ImageRecipeIntent:
    recipe: str
    revision: int
    prompt: str
    negative_prompt: str = ""
    seed: int | None = None
    width: int | None = None
    height: int | None = None
    source: str = ""
    mask: MaskEdit | None = None
    outpaint: OutpaintEdit | None = None
    controlnet: ControlNetUnit | None = None
    face_pass: bool = False
    kind: str = INTENT_IMAGE_RECIPE


Intent = EvalSuiteRunIntent | VideoWorkflowIntent | ImageRecipeIntent


@dataclass(frozen=True)
class BatchFile:
    """A batch that passed every file rule. ``digest`` is the SHA-256 of the canonical JSON.

    ``accepted_warnings`` is the file's declaration; it counts as the opt-in only under ``owner_plan`` (OD-5).
    """

    batch_id: str
    digest: str
    label: str
    reason: str
    created_by: str
    authorization: Authorization
    review: Review
    intents: tuple[Intent, ...]
    plan_digest: str = ""
    accepted_warnings: tuple[str, ...] = ()
    supports: str = ""
    capability: str | None = None
