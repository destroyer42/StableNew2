"""Documented ControlNet model identities and their modality (PR-IMG-CNET-210/220), below both its consumers.

Production dispatch admission (``image_backends.forge_controlnet_units``) and the offline readiness projection
(``assets.resource_readiness``) must agree on which model names a unit of each modality may use, so the policy lives here
once and both import it. A name is compatibility guidance, never a claim of weight integrity or quality; no fuzzy alias
is inferred. Architecture evidence (SDXL header) is a separate fact and is passed in, not computed here.
"""

from __future__ import annotations

from dataclasses import dataclass

from src.assets.controlnet_structure import STATUS_SDXL, name_key

# Exact published model identities, separate from SDXL architecture evidence.
# Full Canny/Depth and Thibaud names: https://github.com/Mikubill/sd-webui-controlnet/discussions/2039
# Xinsir: existing PR-IMG-CNET-210 declaration example; no fuzzy aliases are inferred.
MODEL_MODALITIES = {
    "thibaud_xl_openpose": "openpose",
    "xinsir_openpose_sdxl": "openpose",
    "diffusers_xl_canny_full": "canny",
    "diffusers_xl_depth_full": "depth",
}


def model_problem(modality: str, model: str, architecture: str | None) -> str:
    """Why ``model`` cannot serve a ``modality`` unit (empty when admitted)."""

    if architecture != STATUS_SDXL:
        return (
            "ControlNet weight SDXL architecture is missing, ambiguous, unverified or incompatible."
        )
    known = MODEL_MODALITIES.get(name_key(model))
    if known != modality:
        return f"ControlNet model modality is {'unverified' if known is None else known}; cannot admit {modality}. Choose a documented compatible model."
    return ""


# ------------------------------------------------------------------------------------------------ identity units (CL-0)
#
# A reference-image identity unit differs from a pose unit in two ways: the Forge ``module`` is a *preprocessor that runs on the
# reference picture* (it is never ``None``), and the model is an IP-Adapter family weight, not a structure ControlNet. The
# exact module names are the ones the pinned Forge Neo advertises (``sd_forge_ipadapter``; ``forge_legacy_preprocessors``).
# Every file a method needs is pinned here by SHA-256 and size: the pickle ``.bin`` weights are never loaded, only the
# hash-pinned safetensors conversions (both the upstream ``.bin`` hash and the converted hash are recorded). Provenance
# (repository, revision) lives in ``config/curated_asset_catalog.json``; a test keeps the two in step.

_PICKLE_SUFFIXES = (".bin", ".pt", ".pth", ".ckpt")

IDENTITY_MODALITY = "identity"
IDENTITY_KEYPOINTS_MODALITY = "identity_keypoints"
IDENTITY_MODALITIES = (IDENTITY_MODALITY, IDENTITY_KEYPOINTS_MODALITY)

METHOD_PLUS_FACE = "plus_face"
METHOD_FACEID_PLUS_V2 = "faceid_plus_v2"
METHOD_INSTANTID = "instantid"

#: Where a pinned file is looked for: the A1111-home ``models/ControlNet`` folder, and two folders of the managed Forge's own
#: ``--data-dir`` (``models/ControlNetPreprocessor`` and ``models/insightface/models``). The extension downloads a missing
#: file in the last two at first use, so dispatch verifies them before the request and never leaves that to Forge.
ROOT_CONTROLNET_DIR = "controlnet"
ROOT_FORGE_PREPROCESSOR = "forge_preprocessor"
ROOT_FORGE_INSIGHTFACE = "forge_insightface"
FORGE_DATA_SUBDIRS = {
    ROOT_FORGE_PREPROCESSOR: ("models", "ControlNetPreprocessor"),
    ROOT_FORGE_INSIGHTFACE: ("models", "insightface", "models"),
}


@dataclass(frozen=True, slots=True)
class PinnedFile:
    """One file an identity method needs, by exact bytes. ``upstream_*`` is set for a converted file (its ``.bin`` source)."""

    root: str
    relative: str
    sha256: str
    size: int
    upstream_sha256: str | None = None
    upstream_size: int | None = None


@dataclass(frozen=True, slots=True)
class IdentityModel:
    key: str
    modality: str
    #: The exact Forge preprocessor (``module``) that runs on the reference picture.
    module: str
    method: str
    #: The adapter weight first, then its companions (CLIP-H encoder, insightface packs).
    files: tuple[PinnedFile, ...]


_CLIP_H = PinnedFile(
    ROOT_FORGE_PREPROCESSOR,
    "CLIP-ViT-H-14.safetensors",
    "6ca9667da1ca9e0b0f75e46bb030f7e011f44f86cbfb8d5a36590fcd7507b030",
    2528373448,
)
_BUFFALO_L = tuple(
    PinnedFile(ROOT_FORGE_INSIGHTFACE, f"buffalo_l/{name}", digest, size)
    for name, digest, size in (
        (
            "1k3d68.onnx",
            "df5c06b8a0c12e422b2ed8947b8869faa4105387f199c477af038aa01f9a45cc",
            143607619,
        ),
        (
            "2d106det.onnx",
            "f001b856447c413801ef5c42091ed0cd516fcd21f2d6b79635b1e733a7109dbf",
            5030888,
        ),
        (
            "det_10g.onnx",
            "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
            16923827,
        ),
        (
            "genderage.onnx",
            "4fde69b1c810857b88c64a335084f1c3fe8f01246c9a191b48c7bb756d6652fb",
            1322532,
        ),
        (
            "w600k_r50.onnx",
            "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43",
            174383860,
        ),
    )
)
_ANTELOPEV2 = tuple(
    PinnedFile(ROOT_FORGE_INSIGHTFACE, f"antelopev2/{name}", digest, size)
    for name, digest, size in (
        (
            "1k3d68.onnx",
            "df5c06b8a0c12e422b2ed8947b8869faa4105387f199c477af038aa01f9a45cc",
            143607619,
        ),
        (
            "2d106det.onnx",
            "f001b856447c413801ef5c42091ed0cd516fcd21f2d6b79635b1e733a7109dbf",
            5030888,
        ),
        (
            "genderage.onnx",
            "4fde69b1c810857b88c64a335084f1c3fe8f01246c9a191b48c7bb756d6652fb",
            1322532,
        ),
        (
            "glintr100.onnx",
            "4ab1d6435d639628a6f3e5008dd4f929edf4c4124b1a7169e1048f9fef534cdf",
            260665334,
        ),
        (
            "scrfd_10g_bnkps.onnx",
            "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
            16923827,
        ),
    )
)
_PLUS_FACE_FILE = PinnedFile(
    ROOT_CONTROLNET_DIR,
    "ip-adapter-plus-face_sdxl_vit-h.safetensors",
    "677ad8860204f7d0bfba12d29e6c31ded9beefdf3e4bbd102518357d31a292c1",
    847517512,
)
_FACEID_FILE = PinnedFile(
    ROOT_CONTROLNET_DIR,
    "ip-adapter-faceid-plusv2_sdxl.safetensors",
    "ecf912440e0e89c7e256499c5a10c224a723ccb04630cc46ddda5a72b3505161",
    1487560464,
    upstream_sha256="c6945d82b543700cc3ccbb98d363b837e9c596281607857c74b713a876daf5fb",
    upstream_size=1487555181,
)
_INSTANTID_ADAPTER_FILE = PinnedFile(
    ROOT_CONTROLNET_DIR,
    "instant-id_face-adapter_sdxl.safetensors",
    "6d30337b70349e2f439a918fa6a8d86e36f0e6936b5932f4c7c98ff7544d9d26",
    1691083280,
    upstream_sha256="02b3618e36d803784166660520098089a81388e61a93ef8002aa79a5b1c546e1",
    upstream_size=1691134141,
)
_INSTANTID_CONTROLNET_FILE = PinnedFile(
    ROOT_CONTROLNET_DIR,
    "instant-id_controlnet_sdxl.safetensors",
    "c8127be9f174101ebdafee9964d856b49b634435cf6daa396d3f593cf0bbbb05",
    2502139136,
)

IDENTITY_MODELS: dict[str, IdentityModel] = {
    item.key: item
    for item in (
        IdentityModel(
            "ip-adapter-plus-face_sdxl_vit-h",
            IDENTITY_MODALITY,
            "CLIP-ViT-H (IPAdapter)",
            METHOD_PLUS_FACE,
            (_PLUS_FACE_FILE, _CLIP_H),
        ),
        IdentityModel(
            "ip-adapter-faceid-plusv2_sdxl",
            IDENTITY_MODALITY,
            "InsightFace+CLIP-H (IPAdapter)",
            METHOD_FACEID_PLUS_V2,
            (_FACEID_FILE, _CLIP_H, *_BUFFALO_L),
        ),
        IdentityModel(
            "instant-id_face-adapter_sdxl",
            IDENTITY_MODALITY,
            "InsightFace (InstantID)",
            METHOD_INSTANTID,
            (_INSTANTID_ADAPTER_FILE, *_ANTELOPEV2),
        ),
        IdentityModel(
            "instant-id_controlnet_sdxl",
            IDENTITY_KEYPOINTS_MODALITY,
            "instant_id_face_keypoints",
            METHOD_INSTANTID,
            (_INSTANTID_CONTROLNET_FILE, *_ANTELOPEV2),
        ),
    )
}

#: Every digest the product admits as an identity file (what the catalog's ``identity_*`` capabilities may pin).
IDENTITY_ADMITTED_SHA256 = frozenset(
    pinned.sha256 for model in IDENTITY_MODELS.values() for pinned in model.files
)


def identity_model(model: str) -> IdentityModel | None:
    """The documented identity model a (possibly ``[hash]``-suffixed, path-qualified) name identifies, or ``None``.

    A name that spells a pickle container (``.bin``, ``.pt``, ``.pth``, ``.ckpt``) is never an identity model, even though
    ``name_key`` would strip the extension: only the converted safetensors are pinned.
    """

    base = str(model or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    if base.endswith("]") and " [" in base:
        base = base[: base.rindex(" [")]
    if base.strip().lower().endswith(_PICKLE_SUFFIXES):
        return None
    return IDENTITY_MODELS.get(name_key(model))


def identity_model_problem(modality: str, model: str) -> str:
    """Why ``model`` cannot serve an identity ``modality`` unit (empty when admitted). Name policy only: bytes are pinned."""

    known = identity_model(model)
    if known is None:
        return (
            "Identity model is not one of the documented, hash-pinned identity weights "
            f"({', '.join(sorted(IDENTITY_MODELS))}); cannot admit it. No pickle weight is ever loaded."
        )
    if known.modality != modality:
        return f"Identity model '{known.key}' serves a {known.modality} unit, not {modality}."
    return ""


__all__ = [
    "FORGE_DATA_SUBDIRS",
    "IDENTITY_ADMITTED_SHA256",
    "IDENTITY_KEYPOINTS_MODALITY",
    "IDENTITY_MODALITIES",
    "IDENTITY_MODALITY",
    "IDENTITY_MODELS",
    "IdentityModel",
    "METHOD_FACEID_PLUS_V2",
    "METHOD_INSTANTID",
    "METHOD_PLUS_FACE",
    "MODEL_MODALITIES",
    "PinnedFile",
    "ROOT_CONTROLNET_DIR",
    "ROOT_FORGE_INSIGHTFACE",
    "ROOT_FORGE_PREPROCESSOR",
    "identity_model",
    "identity_model_problem",
    "model_problem",
]
