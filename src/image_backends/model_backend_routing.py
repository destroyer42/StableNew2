"""Which image backend a model *requires*, when it is not a WebUI-family checkpoint (PR-IMG-120).

New still-image work runs on the configured WebUI-family identity (Forge by default). A model that exists only behind
another runtime (Ideogram 4 behind Diffusers) names that runtime here, so construction stamps it instead of the
configured WebUI identity. This is not a fallback and not a backend selector: a persisted explicit identity is never
rewritten, and a conflicting one is refused by the model's own profile.

Additive by design: a later backend package (a Comfy still-image backend, further Diffusers families) appends one
resolver to ``_RESOLVERS``. Resolvers use exact identities or local header evidence without loading or hashing weights.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

logger = logging.getLogger(__name__)


def _ideogram46(model_name: str) -> str | None:
    from src.image_backends.comfy_ideogram46_profile import ideogram46_profile_for_model

    profile = ideogram46_profile_for_model(model_name)
    return profile.backend_id if profile is not None else None


def _klein_comfy(model_name: str) -> str | None:
    from src.image_backends.comfy_klein_profile import klein_comfy_profile_for_model

    profile = klein_comfy_profile_for_model(model_name)
    return profile.backend_id if profile is not None else None


def _zimage_comfy(model_name: str) -> str | None:
    from src.image_backends.comfy_zimage_profile import zimage_comfy_profile_for_model

    profile = zimage_comfy_profile_for_model(model_name)
    return profile.backend_id if profile is not None else None


def _ideogram4(model_name: str) -> str | None:
    from src.image_backends.diffusers_ideogram4_profile import (
        IDEOGRAM4_PROFILE_V1,
        is_ideogram4_model_name,
    )

    return IDEOGRAM4_PROFILE_V1.backend_id if is_ideogram4_model_name(model_name) else None


def _qwen_image(model_name: str) -> str | None:
    from src.image_backends.comfy_qwen_image_profile import qwen_image_profile_for_model

    profile = qwen_image_profile_for_model(model_name)
    return profile.backend_id if profile is not None else None


_RESOLVERS: tuple[Callable[[str], str | None], ...] = (
    _klein_comfy,
    _zimage_comfy,
    _ideogram46,
    _ideogram4,
    _qwen_image,
)


def _ideogram4_offer() -> tuple[str, str] | None:
    from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_V1
    from src.image_backends.diffusers_readiness import check_installation

    if not check_installation().ready:
        return None
    return IDEOGRAM4_PROFILE_V1.display_name, IDEOGRAM4_PROFILE_V1.model_name


def _qwen_image_offers() -> tuple[tuple[str, str], ...]:
    """Offer the published Qwen names with complete local dependencies, without hashing."""

    from src.image_backends.comfy_image_readiness import check_installation, comfy_model_folders
    from src.image_backends.comfy_qwen_image_profile import (
        QWEN_IMAGE_20B_FP8_PROFILE_V1,
        QWEN_IMAGE_PROFILES,
    )

    folders = comfy_model_folders()
    return tuple(
        (profile.display_name, profile.model_name)
        for profile in (*QWEN_IMAGE_PROFILES, QWEN_IMAGE_20B_FP8_PROFILE_V1)
        if check_installation(profile, folders=folders).ready
    )


def _ideogram46_offers() -> tuple[tuple[str, str], ...]:
    """Offer Ideogram 4.6 when its Comfy files are in place (no hashing). Listed before 4.0: the default Ideogram."""

    from src.image_backends.comfy_ideogram46_graphs import check_ideogram46_installation
    from src.image_backends.comfy_ideogram46_profile import LATEST_IDEOGRAM46_PROFILE as profile
    from src.image_backends.comfy_image_readiness import comfy_model_folders

    folders = comfy_model_folders(("loras",))
    if not check_ideogram46_installation(profile, folders=folders, include_caption=False).ready:
        return ()
    return ((profile.display_name, profile.model_name),)


def _klein_comfy_offers() -> tuple[tuple[str, str], ...]:
    """Offer Klein on Comfy beside the Forge checkpoint when its Comfy files are in place (no hashing)."""

    from src.image_backends.comfy_image_readiness import comfy_model_folders
    from src.image_backends.comfy_klein_graphs import check_klein_comfy_installation
    from src.image_backends.comfy_klein_profile import LATEST_KLEIN_COMFY_PROFILE as profile

    if not check_klein_comfy_installation(profile, folders=comfy_model_folders()).ready:
        return ()
    return ((profile.display_name, profile.model_name),)


def _zimage_comfy_offers() -> tuple[tuple[str, str], ...]:
    """Offer each Z-Image Turbo file on Comfy beside its Forge checkpoint when the Comfy files are in place."""

    from src.image_backends.comfy_image_readiness import comfy_model_folders
    from src.image_backends.comfy_zimage_graphs import check_zimage_comfy_installation
    from src.image_backends.comfy_zimage_profile import ZIMAGE_COMFY_PROFILES

    folders = comfy_model_folders()
    return tuple(
        (profile.display_name, profile.model_name)
        for profile in ZIMAGE_COMFY_PROFILES
        if check_zimage_comfy_installation(profile, folders=folders).ready
    )


def _ideogram4_offers() -> tuple[tuple[str, str], ...]:
    offer = _ideogram4_offer()
    return () if offer is None else (offer,)


#: Models offered in the model list because their own runtime is installed: each entry returns its installed
#: (display name, model identity) pairs (a family with several exact variants returns several).
_OFFERS: tuple[Callable[[], tuple[tuple[str, str], ...]], ...] = (
    _ideogram46_offers,
    _klein_comfy_offers,
    _zimage_comfy_offers,
    _ideogram4_offers,
    _qwen_image_offers,
)


def offered_backend_models() -> tuple[tuple[str, str], ...]:
    """Installed non-WebUI models to offer beside the WebUI checkpoints (offline, read-only checks only)."""

    offers: list[tuple[str, str]] = []
    for offer in _OFFERS:
        try:
            offers.extend(offer())
        except Exception:  # noqa: BLE001 - an unreadable install is simply not offered; the backend re-checks
            logger.debug(
                "Not offering %s: its installation could not be read", offer.__name__, exc_info=True
            )
    return tuple(offers)


def required_backend_for_model(model_name: str | None) -> str | None:
    """The non-WebUI backend this model requires, or ``None`` for an ordinary WebUI-family checkpoint."""

    name = str(model_name or "").strip()
    if not name:
        return None
    for resolver in _RESOLVERS:
        backend_id = resolver(name)
        if backend_id:
            return backend_id
    return None


__all__ = ["offered_backend_models", "required_backend_for_model"]
