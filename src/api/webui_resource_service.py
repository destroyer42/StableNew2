"""Refresh WebUI picker resources such as models, samplers, and schedulers as a normalized snapshot."""

from __future__ import annotations

import concurrent.futures
import logging
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.api.client import DEFAULT_SCHEDULERS, SDWebUIClient, normalize_scheduler_names
from src.api.webui_resources import DEFAULT_CLIENT, WebUIResource
from src.api.webui_resources import WebUIResourceService as BaseWebUIResourceService
from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.assets.component_evidence import (
    ARCH_QWEN_IMAGE_DIT,
    ARCH_Z_IMAGE_DIT,
    ComponentEvidence,
    is_qwen_image_20b_fp8,
)
from src.assets.flux_variant import VARIANT_FLUX2_KLEIN_9B, classify_flux_variant
from src.assets.picker_compatibility import PickerEvidence
from src.assets.registry import AssetRegistry
from src.image_backends.comfy_image_readiness import check_installation
from src.image_backends.comfy_qwen_image_profile import QwenImageProfile
from src.image_backends.forge_flux1_profile import Flux1Profile
from src.image_backends.forge_model_files import flux3_refusal, missing_flux1_files
from src.image_backends.model_policy import resolve_model_policy, resolve_model_profile_for_policy
from src.image_backends.model_policy_warnings import (
    publish_shown_warnings,
    unqualified_model_warning,
    unverified_hash_warning,
)
from src.image_backends.model_readiness import assess_model_readiness
from src.pipeline.policy_warnings import PolicyWarning

logger = logging.getLogger(__name__)

CANONICAL_WEBUI_RESOURCE_KEYS: tuple[str, ...] = (
    "models",
    "vaes",
    "samplers",
    "schedulers",
    "upscalers",
    "hypernetworks",
    "embeddings",
    "adetailer_models",
    "adetailer_detectors",
)


#: Forge's face and hand detector lists: plain names, kept like the samplers.
_ADETAILER_KEYS = ("adetailer_models", "adetailer_detectors")


def build_empty_resource_map() -> dict[str, list[Any]]:
    return {key: [] for key in CANONICAL_WEBUI_RESOURCE_KEYS}


def normalize_resource_map(payload: dict[str, Any] | None) -> dict[str, list[Any]]:
    resources = build_empty_resource_map()
    if not payload:
        return resources
    for key in CANONICAL_WEBUI_RESOURCE_KEYS:
        resources[key] = list(payload.get(key) or [])
    return resources


class WebUIResourceService(BaseWebUIResourceService):
    """WebUI resource helper that can refresh all resource lists at once."""

    def __init__(self, client: SDWebUIClient | None = DEFAULT_CLIENT, **kwargs: Any) -> None:
        super().__init__(client=client, **kwargs)

    def refresh_all(self, timeout: float = 5.0) -> dict[str, list[Any]]:
        """Fetch the canonical resource sets defined by the UI dropdowns.

        Args:
            timeout: Maximum seconds to wait for each resource fetch. Default 5.0.

        Returns:
            Dictionary of resource lists. Empty lists returned on timeout/error.
        """
        # Use ThreadPoolExecutor with timeout to prevent indefinite blocking
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=len(CANONICAL_WEBUI_RESOURCE_KEYS)
        ) as executor:
            futures = {
                "models": executor.submit(self._classify_pickers, self.list_models, vae=False),
                "vaes": executor.submit(self._classify_pickers, self.list_vaes, vae=True),
                "samplers": executor.submit(self._fetch_samplers),
                "schedulers": executor.submit(self._fetch_schedulers),
                "upscalers": executor.submit(self.list_upscalers),
                "hypernetworks": executor.submit(self.list_hypernetworks),
                "embeddings": executor.submit(self.list_embeddings),
                "adetailer_models": executor.submit(self.list_adetailer_models),
                "adetailer_detectors": executor.submit(self.list_adetailer_detectors),
            }

            results = build_empty_resource_map()
            for key, future in futures.items():
                try:
                    results[key] = future.result(timeout=timeout) or []
                except concurrent.futures.TimeoutError as exc:
                    fallback = self._kept_or_fallback(key)
                    self._log_refresh_failure(key, exc, fallback)
                    results[key] = fallback
                except Exception as exc:
                    fallback = self._kept_or_fallback(key)
                    self._log_refresh_failure(key, exc, fallback)
                    results[key] = fallback

            return results

    def _classify_pickers(self, list_resources: Callable[[], list[Any]], *, vae: bool) -> list[Any]:
        # Reuse the catalog's paths. Only probe an exact direct child when the endpoint supplies a name alone.
        root = self.root_path / "models" / ("VAE" if vae else "Stable-diffusion")
        registry = AssetRegistry(self.root_path)
        result = []
        shown: dict[str, PolicyWarning] = {}
        for entry in list_resources():
            if not isinstance(entry, WebUIResource):
                result.append(entry)
                continue
            raw = entry.raw or {}
            filename = raw.get("path") or raw.get("filename")
            path = None
            try:
                path = Path(filename) if filename else root / Path(entry.name).name
                if filename and not path.is_absolute() and not raw.get("path"):
                    path = root / path
                evidence = registry.inspect_picker_candidate(path, entry.name, vae=vae)
            except (OSError, ValueError, TypeError):
                evidence = PickerEvidence(ComponentEvidence(error="unreadable local catalog entry"))
            if not vae and evidence.component.dependency_bearing:
                variant = classify_flux_variant(evidence.component)
                compatibility = (
                    CompatibilityProfile(
                        CompatibilityStatus.RESOLVED,
                        ModelFamily.FLUX,
                        (),
                        variant.architecture_id,
                    )
                    if variant is not None
                    else None
                )
                if evidence.component.architecture == ARCH_Z_IMAGE_DIT:
                    compatibility = CompatibilityProfile(
                        CompatibilityStatus.RESOLVED, ModelFamily.Z_IMAGE, (), ARCH_Z_IMAGE_DIT
                    )
                elif evidence.component.architecture == ARCH_QWEN_IMAGE_DIT:
                    architecture = (
                        "qwen_image_20b_fp8"
                        if is_qwen_image_20b_fp8(evidence.component)
                        else ARCH_QWEN_IMAGE_DIT
                    )
                    compatibility = CompatibilityProfile(
                        CompatibilityStatus.RESOLVED, ModelFamily.QWEN_IMAGE, (), architecture
                    )
                policy = resolve_model_policy(
                    entry.name, family_lookup=lambda _, compatibility=compatibility: compatibility
                )
                is_klein9b = variant is not None and variant.variant == VARIANT_FLUX2_KLEIN_9B
                # The dispatch gate already owns the wording and decision for dependency-bearing transformers.
                readiness = assess_model_readiness(
                    entry.name,
                    checkpoint=evidence.component,
                    catalog=None,
                    selected=None,
                    profile_available=policy.qualified,
                    sha256=registry.verified_sha256(path)
                    if is_klein9b and path is not None
                    else None,
                )
                # N1: a model without a qualified profile is a warning that says why and what makes it work.
                warning = unqualified_model_warning(readiness, webui_root=self.root_path)
                refusal = warning.text() if warning is not None else policy.refusal
                if (
                    readiness.tested_note
                ):  # a measured Klein 9B file: known, so no tag and no warning
                    refusal = ""
                is_warning = bool(refusal)
                unloadable = flux3_refusal(evidence.component)
                if unloadable:  # a real block: neither Forge nor ComfyUI can run this family
                    refusal, is_warning, warning = unloadable, False, None
                if warning is not None:
                    shown[entry.name] = warning
                profile = resolve_model_profile_for_policy(policy)
                if isinstance(profile, QwenImageProfile) and profile.structural_transformer:
                    installation = check_installation(profile, model_name=entry.name)
                    if not installation.ready:
                        refusal, is_warning = installation.summary, False
                elif isinstance(profile, Flux1Profile) and variant is not None:
                    if variant.precision not in profile.transformer_precisions:
                        refusal, is_warning = (
                            (
                                f"{profile.display_name} cannot use {variant.precision} precision. "
                                f"Select a transformer in one of: {', '.join(profile.transformer_precisions)}."
                            ),
                            False,
                        )
                    missing = missing_flux1_files(profile, self.root_path)
                    if missing and not refusal:
                        # N1: a real block (missing files) still says exactly what is missing and where it goes.
                        refusal, is_warning = missing, False
                evidence = replace(evidence, refusal=refusal, warning=is_warning)
            elif (
                not vae
                and evidence.family == ModelFamily.SDXL.value
                and path is not None
                and registry.verified_sha256(path) is None
            ):
                shown[entry.name] = unverified_hash_warning(entry.name)
            result.append(replace(entry, picker=replace(evidence, path=path)))
        if not vae:
            publish_shown_warnings(
                shown
            )  # N1: what the picker showed, so Queue can record what was accepted
        return result

    def offline_resources(self) -> dict[str, list[Any]]:
        """Every list with a saved copy, without asking the backend (classification reads file headers: worker)."""

        results = build_empty_resource_map()
        results["models"] = self._classify_pickers(self.offline_models, vae=False)
        results["vaes"] = self._classify_pickers(self.offline_vaes, vae=True)
        results["upscalers"] = self.offline_upscalers()
        results["hypernetworks"] = self.offline_hypernetworks()
        results["embeddings"] = self.list_embeddings()
        results["samplers"] = self.saved_lists.names("samplers")
        results["schedulers"] = self._saved_schedulers()
        for key in _ADETAILER_KEYS:
            results[key] = self.saved_lists.names(key)
        return results

    def _saved_schedulers(self) -> list[str]:
        return self.saved_lists.names("schedulers") or list(DEFAULT_SCHEDULERS)

    def _kept_or_fallback(self, key: str) -> list[Any]:
        """A list that failed or timed out keeps what the backend last answered."""

        if key == "models":
            return self.offline_models()
        if key == "vaes":
            return self.offline_vaes()
        if key == "upscalers":
            return self.offline_upscalers()
        if key == "samplers" or key in _ADETAILER_KEYS:
            return self.saved_lists.names(key)
        if key == "schedulers":
            return self._saved_schedulers()
        return self._fallback_for_resource(key)

    def _fetch_samplers(self) -> list[str]:
        if self.client is None:  # filesystem-only mode: samplers are API-only
            return []
        # A failure reaches ``refresh_all``, which keeps the saved list too.
        names = self._normalize_sampler_names(self.client.get_samplers() or [])
        if names:
            self.saved_lists.save("samplers", names)
            return names
        return self.saved_lists.names("samplers")

    def _fetch_schedulers(self) -> list[str]:
        """Fetch schedulers while preserving a non-empty compatibility result."""
        if self.client is None:  # filesystem-only mode: schedulers are API-only
            return list(DEFAULT_SCHEDULERS)
        try:
            raw = self.client.get_schedulers()
        except Exception as exc:
            fallback = self._saved_schedulers()
            self._log_refresh_failure("schedulers", exc, fallback)
            return fallback

        schedulers = normalize_scheduler_names(raw)
        if schedulers:
            # The client answers a failed or empty request with exactly the built-in defaults, so those are no list seen.
            if schedulers == list(DEFAULT_SCHEDULERS):
                return self._saved_schedulers()
            self.saved_lists.save("schedulers", schedulers)
            return schedulers
        fallback = self._saved_schedulers()
        self._log_refresh_failure(
            "schedulers",
            ValueError("no valid scheduler names in successful response"),
            fallback,
        )
        return fallback

    @staticmethod
    def _fallback_for_resource(key: str) -> list[Any]:
        if key == "schedulers":
            return list(DEFAULT_SCHEDULERS)
        return []

    @staticmethod
    def _log_refresh_failure(key: str, exc: BaseException, fallback: list[Any]) -> None:
        logger.warning(
            "WebUI resource refresh failed resource=%s failure_type=%s reason=%s fallback_used=%s",
            key,
            type(exc).__name__,
            str(exc),
            "yes" if fallback else "no",
        )

    @staticmethod
    def _normalize_sampler_names(data: Iterable[Any]) -> list[str]:
        """Extract sampler names from the API payload into a deduplicated list."""
        seen: set[str] = set()
        values: list[str] = []
        for entry in data:
            name = ""
            if isinstance(entry, dict):
                name = (
                    entry.get("name")
                    or entry.get("label")
                    or entry.get("sampler_name")
                    or entry.get("title")
                    or ""
                )
            else:
                name = str(entry)
            name = name.strip()
            if not name or name in seen:
                continue
            seen.add(name)
            values.append(name)
        return values

    def list_adetailer_models(self) -> list[str]:
        return self._list_adetailer("adetailer_models")

    def list_adetailer_detectors(self) -> list[str]:
        return self._list_adetailer("adetailer_detectors")

    def _list_adetailer(self, key: str) -> list[str]:
        """The live names; an empty or failed answer keeps the last list seen."""

        names: list[str] = []
        getter = getattr(self.client, f"get_{key}", None)
        if callable(getter):
            try:
                names = [str(item).strip() for item in getter() or [] if str(item).strip()]
            except Exception as exc:  # noqa: BLE001 - any failure keeps the saved list
                self._log_refresh_failure(key, exc, self.saved_lists.names(key))
        if names:
            self.saved_lists.save(key, names)
            return names
        return self.saved_lists.names(key)
