"""QWEN-EDIT-APP: the frozen Qwen-Image-Edit-2511 profile and the one source picture of its edit (pure contracts, file checks).

An edit job is one ``img2img`` stage. Its stage configuration carries ``qwen_edit_source``: the file, with the SHA-256 and size
it had when the item was made. It is also the job's only input picture. The files, the 4-step LoRA and every setting are the
ones the owner scored against the Klein edit on 2026-12-24. The profile is reached only by its frozen reference: a selected
model name never becomes an edit.

The whole picture is made anew; the source steers it. There is no other LoRA, negative prompt or mask. One optional second
picture is the *setting* (``qwen_edit_setting``): the edit then puts the person of the source into that place. It goes to the
model as picture 1 and the source as picture 2, the order the owner's rated composed stills used; job, size and lineage
remain the source's.
"""

from __future__ import annotations

import os
import random
import struct
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.image_backends.comfy_image_readiness import (
    ComfyInstallationStatus,
    ModelFolders,
    _check_asset,
    _input_options,
    _sha256,
    comfy_model_folders,
)
from src.image_backends.comfy_klein_edit import KleinReference, file_sha256
from src.image_backends.comfy_qwen_image_assets import ComfyModelAsset, QwenImageResources
from src.image_backends.comfy_qwen_image_profile import (
    _FIXED_EMPTY,
    _MAX_SEED,
    _UNSUPPORTED_FLAGS,
    _UNSUPPORTED_SECTIONS,
)
from src.image_backends.forge_klein_profile import (
    EDIT_STAGE_CHAIN,
    MODE_SINGLE_REFERENCE_EDIT,
    KleinProfileError,
    _model_key,
)
from src.image_backends.image_backend_types import (
    COMFY_IMAGE_BACKEND_ID,
    resolve_image_backend_id,
)
from src.image_backends.qwen_edit_graph import CORE_CLASSES, Graph, build_qwen_edit_graph

QWEN_EDIT_METADATA_KEY = "qwen_single_reference_edit"
QWEN_EDIT_SOURCE_KEY = "qwen_edit_source"
#: The optional setting picture, frozen like the source.
QWEN_EDIT_SETTING_KEY = "qwen_edit_setting"
QWEN_EDIT_STAGES: tuple[str, ...] = tuple(EDIT_STAGE_CHAIN)
QWEN_EDIT_DENOISE = 1.0
#: The model works in 16-pixel patches (8 in the VAE, 2 in the model), so the result's sides are the source's floored to it.
EDIT_MULTIPLE = 16
EDIT_MIN_SIDE = 256
EDIT_MAX_SIDE = 1536
#: The model holds the source (about one megapixel) and the result at once. The scored size is 768x1024.
EDIT_MAX_PIXELS = 1536 * 1536 // 2
#: Said wherever the edit is offered.
EDIT_LIMITS_TEXT = f"sides from {EDIT_MIN_SIDE} to {EDIT_MAX_SIDE} pixels and at most {EDIT_MAX_PIXELS / 1e6:.2f} megapixels"
_EDIT_KEYS = frozenset({QWEN_EDIT_SOURCE_KEY, QWEN_EDIT_SETTING_KEY, "denoising_strength", "extra"})
_MASK_KEYS = ("mask_image_path", "mask_path", "image_edit_inputs")


class QwenEditProfileError(KleinProfileError):
    """A Qwen edit is outside what its profile runs."""


@dataclass(frozen=True, slots=True)
class QwenEditProfile:
    profile_id: str
    display_name: str
    diffusion_model: ComfyModelAsset
    step_lora: ComfyModelAsset
    text_encoder: ComfyModelAsset
    vae: ComfyModelAsset
    graph_id: str
    graph_version: str
    version: int = 1
    family: str = "qwen_image"
    backend_id: str = COMFY_IMAGE_BACKEND_ID
    modes: tuple[str, ...] = (MODE_SINGLE_REFERENCE_EDIT,)
    steps: int = 4
    cfg_scale: float = 1.0
    sampler: str = "euler"
    scheduler: str = "simple"
    shift: float = 3.1
    cfg_norm: float = 1.0
    lora_strength: float = 1.0
    licence: str = "apache-2.0"
    qualification_status: str = "comfy_comparison_20261224_not_product_run"
    max_loras: int = 0
    resources: QwenImageResources = QwenImageResources(
        min_free_vram_bytes=11 * 1024**3, min_free_ram_bytes=28 * 1024**3
    )

    @property
    def model_name(self) -> str:
        return self.diffusion_model.filename

    @property
    def assets(self) -> tuple[ComfyModelAsset, ...]:
        return (self.diffusion_model, self.step_lora, self.text_encoder, self.vae)

    def reference(self) -> dict[str, Any]:
        return {"id": self.profile_id, "version": self.version}


QWEN_EDIT_PROFILE = QwenEditProfile(
    profile_id="qwen_image_edit_2511_int8_4step_comfy",
    display_name="Qwen Image Edit 2511 (Comfy)",
    diffusion_model=ComfyModelAsset(
        "diffusion_model",
        "diffusion_models",
        "qwen_image_edit_2511_int8_convrot.safetensors",
        20_499_083_824,
        "11b5af5ac601821d73930c84846c9a158e67177356daf927ce1c8d10f3963829",
    ),
    step_lora=ComfyModelAsset(
        "step_lora",
        "loras",
        "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors",
        849_608_296,
        "22226e8d05d354bb356627d428809f5afd7819399b077238a2b70a82883a904f",
    ),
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
        "qwenImage_qwenImageVAE.safetensors",
        253_806_246,
        "a70580f0213e67967ee9c95f05bb400e8fb08307e017a924bf3441223e023d1f",
    ),
    graph_id="qwen_image_edit_2511_1_reference",
    graph_version="1.0.0",
)
_FILE_WORDS = {
    "diffusion_model": "model",
    "step_lora": "4-step LoRA",
    "text_encoder": "text encoder",
    "vae": "VAE",
}


# -- the graph ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class QwenEditGraph:
    graph_id: str
    version: str
    required_node_classes: tuple[str, ...]
    #: Hash of the graph built with neutral slot values (``edit_template``); a test pins it.
    template_sha256: str

    def reference(self) -> dict[str, str]:
        return {
            "id": self.graph_id,
            "version": self.version,
            "template_sha256": self.template_sha256,
        }


QWEN_EDIT_GRAPH = QwenEditGraph(
    QWEN_EDIT_PROFILE.graph_id,
    QWEN_EDIT_PROFILE.graph_version,
    # The picture starts from an empty latent, so the blueprint's scaler and encode are not used.
    tuple(kind for kind in CORE_CLASSES if kind not in ("FluxKontextImageScale", "VAEEncode")),
    "7092cf2a17c0d10d45c0e28278de7d1b50667dcebd3a9c26817a5349c464eb0b",
)


def build_edit_graph(
    profile: QwenEditProfile,
    *,
    prompt: str,
    image: str,
    width: int,
    height: int,
    seed: int,
    filename_prefix: str,
    setting: str | None = None,
) -> Graph:
    """The scored graph; only the instruction, picture, size, seed and output name are slots.

    A ``setting`` picture is given first and the person second, as in the composed stills the owner rated.
    """

    return build_qwen_edit_graph(
        unet=profile.diffusion_model.filename,
        clip=profile.text_encoder.filename,
        vae=profile.vae.filename,
        lora=profile.step_lora.filename,
        images=[setting, image] if setting else [image],
        prompt=prompt,
        seed=seed,
        width=width,
        height=height,
        prefix=filename_prefix,
        steps=profile.steps,
        cfg=profile.cfg_scale,
        sampler=profile.sampler,
        scheduler=profile.scheduler,
        shift=profile.shift,
        cfg_norm=profile.cfg_norm,
        lora_strength=profile.lora_strength,
        negative="",
        latent="empty",
    )


def edit_template(profile: QwenEditProfile) -> Graph:
    return build_edit_graph(
        profile, prompt="", image="a", width=1024, height=1024, seed=0, filename_prefix="x"
    )


def probe_qwen_edit_graph(profile: QwenEditProfile, object_info: Any) -> tuple[str, ...]:
    """Problems that stop the graph from running on this ComfyUI; empty when it can be queued."""

    if not isinstance(object_info, Mapping) or not object_info:
        return ("ComfyUI returned no node information",)
    problems = [
        f"ComfyUI has no '{kind}' node"
        for kind in QWEN_EDIT_GRAPH.required_node_classes
        if kind not in object_info
    ]
    for kind, name, expected in (
        ("UNETLoader", "unet_name", profile.diffusion_model.filename),
        ("LoraLoaderModelOnly", "lora_name", profile.step_lora.filename),
        ("CLIPLoader", "clip_name", profile.text_encoder.filename),
        ("CLIPLoader", "type", "qwen_image"),
        ("VAELoader", "vae_name", profile.vae.filename),
        ("KSampler", "sampler_name", profile.sampler),
        ("KSampler", "scheduler", profile.scheduler),
    ):
        if kind in object_info and expected not in _input_options(object_info, kind, name):
            problems.append(f"ComfyUI does not list '{expected}' for {kind}.{name}")
    return tuple(problems)


# -- the files ---------------------------------------------------------------------------------------------------------


def check_qwen_edit_installation(
    profile: QwenEditProfile,
    *,
    folders: ModelFolders | None = None,
    verify_sha256: bool = False,
    hasher: Callable[[Path], str] = _sha256,
) -> ComfyInstallationStatus:
    """Check the pinned files in the configured Comfy model folders without loading weights. Never raises."""

    try:
        resolved = comfy_model_folders(("loras",)) if folders is None else folders
    except (OSError, ValueError) as exc:
        return ComfyInstallationStatus(False, (f"Local model identity cannot be verified: {exc}",))
    problems: list[str] = []
    paths: dict[str, str] = {}
    for asset in profile.assets:
        path, asset_problems = _check_asset(asset, resolved, verify_sha256, hasher)
        problems.extend(asset_problems)
        if path is not None:
            paths[asset.filename] = path
    ready = not problems
    return ComfyInstallationStatus(
        ready, tuple(problems), paths, sha256_verified=ready and verify_sha256
    )


def qwen_edit_files_problem(profile: QwenEditProfile = QWEN_EDIT_PROFILE) -> str | None:
    """Why ComfyUI has not got this model's files, in plain words, or ``None``. Looks at names and sizes only."""

    try:
        folders = comfy_model_folders(("loras",))
    except (OSError, ValueError) as exc:
        return f"StableNew cannot read ComfyUI's model folders ({exc})."
    missing: list[str] = []
    wrong: list[str] = []
    for asset in profile.assets:
        path, problems = _check_asset(asset, folders, False, _sha256)
        if problems:
            words = f"{_FILE_WORDS[asset.role]} {asset.filename}"
            (missing if path is None else wrong).append(words)
    parts = []
    if missing:
        parts.append(f"ComfyUI does not have these Qwen edit files: {', '.join(missing)}.")
    if wrong:
        parts.append(f"These Qwen edit files have the wrong size: {', '.join(wrong)}.")
    return " ".join(parts) or None


def require_qwen_edit_files(profile: QwenEditProfile = QWEN_EDIT_PROFILE) -> None:
    """Refuse an edit whose files are not there, before it waits in the queue."""

    problem = qwen_edit_files_problem(profile)
    if problem is not None:
        raise QwenEditProfileError(problem)


# -- the profile reference ---------------------------------------------------------------------------------------------


def qwen_edit_profile_for_reference(reference: Any) -> QwenEditProfile | None:
    """Resolve a persisted ``{"id", "version"}``; ``None`` if it is not this id. An unknown version raises."""

    profile = QWEN_EDIT_PROFILE
    if not isinstance(reference, Mapping) or reference.get("id") != profile.profile_id:
        return None
    if type(reference.get("version")) is not int or dict(reference) != profile.reference():
        raise QwenEditProfileError(
            f"Unsupported {profile.display_name} profile reference; only immutable v{profile.version} supported"
        )
    return profile


def frozen_qwen_edit_profile(backend_options: Any) -> QwenEditProfile | None:
    image = backend_options.get("image") if isinstance(backend_options, Mapping) else None
    return qwen_edit_profile_for_reference(
        image.get("model_profile") if isinstance(image, Mapping) else None
    )


def runs_qwen_edit(backend_options: Any, stages: Iterable[str]) -> bool:
    """Whether ComfyUI runs these stages as a Qwen edit; only its frozen profile there counts."""

    if tuple(stages) != QWEN_EDIT_STAGES:
        return False
    try:
        profile = frozen_qwen_edit_profile(backend_options)
    except QwenEditProfileError:
        return False
    return profile is not None and resolve_image_backend_id(backend_options) == profile.backend_id


# -- the source picture ------------------------------------------------------------------------------------------------


def edit_output_size(width: int, height: int) -> tuple[int, int]:
    """The size of the result: the source's sides, each floored to the model's 16-pixel grid."""

    return width // EDIT_MULTIPLE * EDIT_MULTIPLE, height // EDIT_MULTIPLE * EDIT_MULTIPLE


def output_size_note(source: KleinReference) -> str:
    """What to say when the result is not exactly the source's size, else ``""``."""

    width, height = edit_output_size(source.width, source.height)
    if (width, height) == (source.width, source.height):
        return ""
    return f"The result is {width}x{height}, because Qwen makes sides in steps of {EDIT_MULTIPLE} pixels."


def check_edit_size(profile: QwenEditProfile, width: Any, height: Any) -> tuple[int, int]:
    whole = type(width) is int and type(height) is int
    if (
        not whole
        or min(width, height) < EDIT_MIN_SIDE
        or max(width, height) > EDIT_MAX_SIDE
        or width * height > EDIT_MAX_PIXELS
    ):
        raise QwenEditProfileError(
            f"The picture to edit is {width}x{height}; {profile.display_name} edits pictures with {EDIT_LIMITS_TEXT}."
        )
    return width, height


def check_edit_instruction(profile: QwenEditProfile, prompt: Any) -> str:
    text = str(prompt or "").strip()
    if not text:
        raise QwenEditProfileError("Describe the edit: the Qwen edit instruction is empty.")
    if "<lora:" in text.lower():
        raise QwenEditProfileError(f"{profile.display_name} takes no LoRA with an edit.")
    return text


def freeze_edit_source(profile: QwenEditProfile, path: str | Path) -> KleinReference:
    """The picture as it is now; refuses one that is missing, unreadable or outside the edit's sizes."""

    from PIL import Image, ImageOps

    source = Path(path)
    if not source.is_file():
        raise QwenEditProfileError(f"The picture to edit was not found: {source.name}")
    try:
        with Image.open(source) as image:
            # ComfyUI turns a photo upright by its EXIF note before it uses it, so the upright size is the real one.
            width, height = ImageOps.exif_transpose(image).size
    except (OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError) as exc:
        raise QwenEditProfileError(f"The picture to edit cannot be read: {source.name}") from exc
    check_edit_size(profile, width, height)
    return KleinReference(str(source), file_sha256(source), width, height)


def freeze_edit_setting(path: str | Path) -> KleinReference:
    """The setting picture as it is now. Any size will do: the model scales it, and the result keeps the source's size."""

    from PIL import Image, ImageOps

    setting = Path(path)
    if not setting.is_file():
        raise QwenEditProfileError(f"The setting picture was not found: {setting.name}")
    try:
        with Image.open(setting) as image:
            width, height = ImageOps.exif_transpose(image).size
    except (OSError, ValueError, SyntaxError, struct.error, Image.DecompressionBombError) as exc:
        raise QwenEditProfileError(f"The setting picture cannot be read: {setting.name}") from exc
    return KleinReference(str(setting), file_sha256(setting), width, height)


def verify_edit_source(source: KleinReference, *, label: str = "picture to edit") -> None:
    """The file must still be exactly the one the edit was made for."""

    path = Path(source.path)
    if not path.is_file():
        raise QwenEditProfileError(f"The {label} is missing: {source.name}")
    if file_sha256(path) != source.sha256:
        raise QwenEditProfileError(
            f"The {label} changed after the edit was made, so nothing was edited: {source.name}"
        )


def verify_edit_setting(setting: KleinReference | None) -> None:
    if setting is not None:
        verify_edit_source(setting, label="setting picture")


def qwen_edit_setting(stage: Mapping[str, Any]) -> KleinReference | None:
    """The frozen setting picture of an edit stage, or ``None`` for the usual edit of one picture. Reads no file."""

    extra = stage.get("extra")
    frozen = {**stage, **(extra if isinstance(extra, Mapping) else {})}.get(QWEN_EDIT_SETTING_KEY)
    if frozen in (None, {}):
        return None
    frozen = frozen if isinstance(frozen, Mapping) else {}
    path, sha256 = str(frozen.get("path") or ""), str(frozen.get("sha256") or "").lower()
    width, height = frozen.get("width"), frozen.get("height")
    if not path or len(sha256) != 64 or type(width) is not int or type(height) is not int:
        raise QwenEditProfileError("The setting picture must be frozen with its file and SHA-256")
    return KleinReference(path, sha256, width, height)


def _path_key(path: Any) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def validate_qwen_edit_config(
    profile: QwenEditProfile, config: Mapping[str, Any], *, negative: str = ""
) -> None:
    """Refuse settings other than the scored ones."""

    name = profile.display_name
    if str(negative or "").strip():
        raise QwenEditProfileError(f"{name} takes no negative prompt")
    for key in _FIXED_EMPTY:
        if str(config.get(key) or "").strip():
            raise QwenEditProfileError(f"{name} takes no {key.replace('_', ' ')}")
    for key in (*_UNSUPPORTED_FLAGS, *_UNSUPPORTED_SECTIONS):
        if config.get(key) not in (None, False, "", 0, [], {}):
            raise QwenEditProfileError(f"{name} does not support '{key}'")
    for key, fixed in (("steps", profile.steps), ("cfg_scale", profile.cfg_scale)):
        value = config.get(key)
        if value not in (None, 0) and float(value) != fixed:
            raise QwenEditProfileError(f"{name} runs at {fixed:g} {key.replace('_scale', '')} only")


def qwen_edit_source(
    profile: QwenEditProfile,
    stage: Mapping[str, Any],
    *,
    input_paths: Sequence[Any],
    prompt: str,
    negative: str = "",
    declared_loras: Any = None,
) -> KleinReference:
    """Check one frozen edit stage and return its source picture. Reads no file."""

    name = profile.display_name
    check_edit_instruction(profile, prompt)
    if declared_loras:
        raise QwenEditProfileError(f"{name} takes no LoRA with an edit.")
    extra = stage.get("extra")
    extra = extra if isinstance(extra, Mapping) else {}
    merged = {**stage, **extra}
    if any(merged.get(key) for key in _MASK_KEYS):
        raise QwenEditProfileError(f"{name} takes no mask with an edit.")
    for section in (stage, extra):
        validate_qwen_edit_config(
            profile,
            {key: value for key, value in section.items() if key not in _EDIT_KEYS},
            negative=negative,
        )
        denoise = section.get("denoising_strength")
        if denoise is not None and float(denoise) != QWEN_EDIT_DENOISE:
            raise QwenEditProfileError(f"{name} edits at denoise {QWEN_EDIT_DENOISE:g} only")
    frozen = merged.get(QWEN_EDIT_SOURCE_KEY)
    frozen = frozen if isinstance(frozen, Mapping) else {}
    path, sha256 = str(frozen.get("path") or ""), str(frozen.get("sha256") or "").lower()
    if not path or len(sha256) != 64:
        raise QwenEditProfileError(
            f"{name} edits a picture only as an explicit edit with its frozen file and SHA-256"
        )
    width, height = check_edit_size(profile, frozen.get("width"), frozen.get("height"))
    if [_path_key(item) for item in input_paths] != [_path_key(path)]:
        raise QwenEditProfileError(
            f"{name} edits exactly one input picture, and it must be the one the edit was made for"
        )
    for key, expected in zip(("width", "height"), edit_output_size(width, height), strict=True):
        if merged.get(key) not in (None, expected):
            raise QwenEditProfileError(f"{name} makes an edit at the picture's own size")
    return KleinReference(path, sha256, width, height)


def edit_source_from_njr(profile: QwenEditProfile, njr: Any) -> KleinReference:
    if getattr(njr, "positive_embeddings", None) or getattr(njr, "negative_embeddings", None):
        raise QwenEditProfileError(f"{profile.display_name} takes no embeddings")
    stage = next(
        (
            s
            for s in getattr(njr, "stage_chain", None) or ()
            if s.stage_type in QWEN_EDIT_STAGES and getattr(s, "enabled", False)
        ),
        None,
    )
    if stage is None:
        raise QwenEditProfileError(f"{profile.display_name} has no enabled edit stage")
    return qwen_edit_source(
        profile,
        stage.to_dict(),
        input_paths=list(getattr(njr, "input_image_paths", None) or ()),
        prompt=str(getattr(njr, "positive_prompt", "") or ""),
        negative=str(getattr(njr, "negative_prompt", "") or ""),
        declared_loras=getattr(njr, "lora_tags", None),
    )


def edit_setting_from_njr(njr: Any) -> KleinReference | None:
    stages = [s for s in getattr(njr, "stage_chain", None) or () if getattr(s, "enabled", False)]
    return qwen_edit_setting(stages[0].to_dict()) if stages else None


def validate_qwen_edit_njr(njr: Any, stage_names: list[str] | None = None) -> None:
    """Pure admission check of a persisted/replayed NJR (a no-op for every job without this frozen profile)."""

    options = getattr(njr, "backend_options", None) or {}
    profile = frozen_qwen_edit_profile(options)
    if profile is None:
        return
    if _model_key(str(getattr(njr, "base_model", None) or "")) != _model_key(profile.model_name):
        raise QwenEditProfileError(f"{profile.display_name} requires its exact model selection")
    if resolve_image_backend_id(options) != profile.backend_id:
        raise QwenEditProfileError(
            f"{profile.display_name} runs only on the '{profile.backend_id}' backend"
        )
    stages = (
        list(stage_names)
        if stage_names is not None
        else [
            s.stage_type
            for s in getattr(njr, "stage_chain", None) or ()
            if getattr(s, "enabled", False)
        ]
    )
    if tuple(stages) != QWEN_EDIT_STAGES:
        raise QwenEditProfileError(f"{profile.display_name} only edits one existing picture")
    edit_source_from_njr(profile, njr)
    edit_setting_from_njr(njr)


@dataclass(frozen=True, slots=True)
class QwenEditPlan:
    width: int
    height: int
    seed: int
    requested_seed: int | None


def resolve_qwen_edit_plan(
    profile: QwenEditProfile,
    source: KleinReference,
    *,
    seed: Any,
    images: Any = 1,
    rng: random.Random | None = None,
) -> QwenEditPlan:
    if images not in (None, 1):
        raise QwenEditProfileError(f"{profile.display_name} makes one image per job")
    requested = seed if type(seed) is int and seed != -1 else None
    if requested is not None and not 0 <= requested <= _MAX_SEED:
        raise QwenEditProfileError(f"{profile.display_name} seeds run from 0 to {_MAX_SEED}")
    actual = (
        requested if requested is not None else (rng or random.SystemRandom()).randint(0, _MAX_SEED)
    )
    return QwenEditPlan(*edit_output_size(source.width, source.height), actual, requested)


def qwen_edit_config(
    source: KleinReference, setting: KleinReference | None = None
) -> dict[str, Any]:
    """The complete, frozen reprocess configuration of one edit."""

    profile = QWEN_EDIT_PROFILE
    width, height = edit_output_size(source.width, source.height)
    recipe = {
        "model": profile.model_name,
        "steps": profile.steps,
        "cfg_scale": profile.cfg_scale,
        "sampler_name": profile.sampler,
        "scheduler": profile.scheduler,
        "width": width,
        "height": height,
    }
    return {
        **recipe,
        "img2img": {
            **recipe,
            "denoising_strength": QWEN_EDIT_DENOISE,
            QWEN_EDIT_SOURCE_KEY: source.to_dict(),
            **({QWEN_EDIT_SETTING_KEY: setting.to_dict()} if setting else {}),
        },
        "model_name": profile.model_name,
        "negative_prompt": "",
        "prompt_optimizer": {"enabled": False},
        "pipeline": {
            "txt2img_enabled": False,
            "img2img_enabled": True,
            "apply_global_positive_txt2img": False,
            "apply_global_negative_txt2img": False,
            "apply_global_negative_img2img": False,
            "apply_global_negative_adetailer": False,
            "apply_global_negative_upscale": False,
        },
        "global_positive_prompt": "",
        "global_negative_prompt": "",
        "global_prompt_policy_source": "frozen_njr",
        "backend_options": {
            "image": {"backend_id": profile.backend_id, "model_profile": profile.reference()}
        },
    }


def qwen_edit_policy_note(profile: QwenEditProfile) -> str:
    return (
        f"Qwen Image Edit 2511 edits one existing picture on StableNew's managed ComfyUI from an instruction in plain "
        f"words ({profile.steps} steps); the picture has {EDIT_LIMITS_TEXT}. No other LoRA, negative prompt or mask; "
        "a clip's setting picture is the only second picture. Not yet qualified through StableNew on the GPU."
    )
