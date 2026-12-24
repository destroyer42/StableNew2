"""Forge WebUI transport adapter (PR-IMG-FORGE-100).

``SDWebUIClient`` remains the A1111 client and the transport for every endpoint that Forge Neo
exposes with the same contract (``txt2img``, ``img2img``, ``extra-single-image``, ``progress``,
``interrupt``, ``options``, ``cmd-flags``, ``sd-models``, ``samplers``, ``schedulers``,
``upscalers``, ``scripts``, ``script-info``). Forge Neo differs in its VAE contract
(verified against the frozen source in
``config/forge_qualification_runtime.json``):

* The VAE/text-encoder listing is ``GET /sdapi/v1/sd-modules`` (there is no ``/sd-vae``); entries
  keep the ``{"model_name", "filename"}`` shape, so they normalize directly into StableNew's
  existing VAE resource contract.
* The ``sd_vae`` option is a non-interactive "Automatic" placeholder. The effective VAE is the
  ``forge_additional_modules`` option, written by module *name* (file basename) and read back as a
  list of file paths. Forge **silently drops** a module name it does not know, which would clear the
  VAE, so every write is verified by reading the option back and a mismatch raises before any
  generation can be dispatched.
* Checkpoint writes can wait for the local options throttle after verified module cleanup.

No generic runner code needs Forge field knowledge; this class is created only by the runtime-ports
seam for the configured ``forge_webui`` runtime identity.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Sequence
from typing import Any

from src.api.client import SDWebUIClient

logger = logging.getLogger(__name__)

SD_MODULES_ENDPOINT = "/sdapi/v1/sd-modules"
#: Read-only ControlNet capability endpoints of the built-in Forge ControlNet extension (PR-IMG-CNET-210).
CONTROLNET_MODELS_ENDPOINT = "/controlnet/model_list"
CONTROLNET_MODULES_ENDPOINT = "/controlnet/module_list"
CONTROLNET_VERSION_ENDPOINT = "/controlnet/version"
FORGE_MODULES_OPTION = "forge_additional_modules"
_AUTOMATIC_VAE_NAMES = frozenset({"", "automatic", "none"})
_MODULE_EXTENSIONS = (".safetensors", ".sft", ".pt", ".pth", ".ckpt", ".bin", ".gguf")


class ForgeVAEError(RuntimeError):
    """A requested VAE could not be selected or verified on the Forge endpoint."""


def normalize_sd_modules(payload: Any) -> list[dict[str, Any]]:
    """Normalize Forge's ``/sd-modules`` response into StableNew's VAE resource contract."""

    if not isinstance(payload, list):
        return []
    normalized: list[dict[str, Any]] = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("model_name") or "").strip()
        if not name:
            continue
        normalized.append({"model_name": name, "filename": str(entry.get("filename") or "")})
    return normalized


def _module_key(value: str) -> str:
    return os.path.basename(str(value or "").strip().replace("\\", "/")).lower()


def _strip_extension(value: str) -> str:
    lowered = value.lower()
    for ext in _MODULE_EXTENSIONS:
        if lowered.endswith(ext):
            return lowered[: -len(ext)]
    return lowered


def module_set_key(names: Sequence[str] | None) -> list[str]:
    """Order- and extension-insensitive identity of a module selection (``[]`` is "Automatic")."""

    return sorted(
        _strip_extension(_module_key(item)) for item in names or [] if str(item or "").strip()
    )


class ForgeWebUIClient(SDWebUIClient):
    """``SDWebUIClient`` with Forge Neo's VAE/module contract."""

    extras_face_restore_supported = False
    #: The last module read-back (file names; ``None`` = unknown), for the job manifest. Never used to decide.
    observed_modules: list[str] | None = None

    @staticmethod
    def _get_default_adetailer_models() -> list[str]:
        """Detectors to advertise when the endpoint's own list is unavailable: only the managed runtime's accepted set.

        The generic A1111 default (yolov8s variants, person segmentation, MediaPipe) is not installed in the managed
        Forge runtime, so offering it would present controls that fail at execution.
        """

        from src.utils.managed_forge_runtime import accepted_detector_names

        return list(accepted_detector_names())

    def get_module_catalog(self) -> list[dict[str, Any]] | None:
        """Forge's ``/sd-modules`` catalog: ``None`` when it could not be read, a list (possibly empty) when Forge answered.

        The tri-state lets readiness tell "Forge lists no modules" from "the read failed, was in startup grace or on
        cooldown". ``get_vae_models`` keeps its historical contract (``[]`` on any failure) on top of this one read.
        """

        endpoint = SD_MODULES_ENDPOINT
        if self._resource_endpoint_startup_grace_active(endpoint):
            return None
        if self._resource_endpoint_on_cooldown(endpoint):
            return None

        with self._request_context("get", endpoint, timeout=10) as response:
            if response is None:
                self._mark_resource_endpoint_failed(endpoint)
                return None
            try:
                data = response.json()
            except ValueError as exc:
                logger.error("Failed to parse Forge module response: %s", exc)
                self._mark_resource_endpoint_failed(endpoint)
                return None

        self._clear_resource_endpoint_failure(endpoint)
        modules = normalize_sd_modules(data)
        logger.debug("Retrieved %s Forge VAE/text-encoder modules", len(modules))
        return modules

    def get_vae_models(self) -> list[dict[str, Any]]:
        catalog = self.get_module_catalog()
        return catalog if catalog is not None else []

    def get_loras(self) -> list[dict[str, Any]] | None:
        """LoRAs the serving Forge lists (``GET /sdapi/v1/loras``): ``name``, ``alias``, ``path``.

        Read-only evidence of what Forge itself will load; ``None`` when the listing cannot be read. It is never
        an identity authority (``AssetRegistry`` is) and never refreshes or edits Forge's catalog.
        """

        endpoint = "/sdapi/v1/loras"
        with self._request_context("get", endpoint, timeout=20) as response:
            if response is None:
                return None
            try:
                data = response.json()
            except ValueError:
                return None
        if not isinstance(data, list):
            return None
        return [
            {
                "name": str(item.get("name") or ""),
                "alias": str(item.get("alias") or ""),
                "path": str(item.get("path") or ""),
            }
            for item in data
            if isinstance(item, dict)
        ]

    def _read_controlnet_json(self, endpoint: str) -> Any:
        """One fresh, single-attempt, read-only GET of a ControlNet endpoint; ``None`` when it did not answer."""

        try:
            with self._request_context("get", endpoint, timeout=10, max_retries=1) as response:
                if response is None:
                    return None
                try:
                    return response.json()
                except ValueError:
                    return None
        except Exception:  # noqa: BLE001 - an unavailable extension is an absent capability, never a crash
            logger.debug("ControlNet endpoint %s could not be read", endpoint, exc_info=True)
            return None

    #: Forge registers the ControlNet extension's routes after the main API answers, so the first ControlNet job after
    #: a managed start can see 404s for a short while. Bounded: a real absence still refuses once this elapses.
    controlnet_ready_timeout_s: float = 75.0
    controlnet_ready_poll_s: float = 2.0
    _controlnet_clock = staticmethod(time.monotonic)
    _controlnet_sleep = staticmethod(time.sleep)

    def await_controlnet_routes(
        self, timeout_s: float | None = None, poll_interval_s: float | None = None
    ) -> bool:
        """Wait (bounded) until ``/controlnet/model_list`` answers; ``False`` when it never did within the bound.

        Read-only. Returns at once when the routes already answer, so a warm Forge pays one request. The caller
        still reads the full catalog afterwards and refuses with its usual error when this returns ``False``.
        """

        budget = self.controlnet_ready_timeout_s if timeout_s is None else timeout_s
        interval = self.controlnet_ready_poll_s if poll_interval_s is None else poll_interval_s
        deadline = self._controlnet_clock() + max(float(budget), 0.0)
        waited = False
        while True:
            payload = self._read_controlnet_json(CONTROLNET_MODELS_ENDPOINT)
            raw = payload.get("model_list") if isinstance(payload, dict) else payload
            if isinstance(raw, list):
                if waited:
                    logger.info("Forge ControlNet routes became available after a startup wait")
                return True
            if self._controlnet_clock() >= deadline:
                logger.warning(
                    "Forge ControlNet routes did not appear within %.0f s", max(float(budget), 0.0)
                )
                return False
            waited = True
            self._controlnet_sleep(max(float(interval), 0.0))

    def get_controlnet_catalog(self) -> dict[str, Any]:
        """What the running Forge advertises for ControlNet (read-only; never installs, enables or edits anything).

        ``models`` / ``modules`` are lists of exact advertised names, or ``None`` when that endpoint did not answer
        (the extension is not registered, Forge is busy or the response was malformed). ``version`` is the extension's
        API version when reported. Every value is fresh: nothing is cached because dispatch must not trust a stale read.
        """

        def names(payload: Any, key: str) -> list[str] | None:
            raw = payload.get(key) if isinstance(payload, dict) else payload
            if not isinstance(raw, list):
                return None
            return [str(item) for item in raw if isinstance(item, str) and item.strip()]

        models = names(self._read_controlnet_json(CONTROLNET_MODELS_ENDPOINT), "model_list")
        modules = names(self._read_controlnet_json(CONTROLNET_MODULES_ENDPOINT), "module_list")
        version_payload = self._read_controlnet_json(CONTROLNET_VERSION_ENDPOINT)
        version = version_payload.get("version") if isinstance(version_payload, dict) else None
        return {
            "models": models,
            "modules": modules,
            "version": version
            if isinstance(version, int) and not isinstance(version, bool)
            else None,
        }

    def _resolve_module_name(self, requested: str, *, noun: str = "VAE") -> str:
        """Map a requested module name onto an exact Forge module name, or raise."""

        modules = self.get_vae_models()
        by_key = {_module_key(m["model_name"]): m["model_name"] for m in modules}
        key = _module_key(requested)
        if key in by_key:
            return by_key[key]
        stripped = {_strip_extension(k): v for k, v in by_key.items()}
        if _strip_extension(key) in stripped:
            return stripped[_strip_extension(key)]
        raise ForgeVAEError(
            f"{noun} '{requested}' is not listed by the Forge endpoint ({SD_MODULES_ENDPOINT}); "
            "refusing to write it because Forge would silently clear the module selection."
        )

    def set_vae(self, vae_name: str) -> bool:
        """Select one VAE module (or clear to Automatic) through the verified module write."""

        requested = str(vae_name or "").strip()
        if requested.lower() in _AUTOMATIC_VAE_NAMES:
            return self._write_modules([], noun="VAE", strict=False)
        return self._write_modules([requested], noun="VAE", strict=False)

    def set_additional_modules(self, modules: Sequence[str]) -> bool:
        """Select the complete Forge module set (e.g. a text encoder plus a VAE) in one write.

        Every requested module is resolved against ``/sdapi/v1/sd-modules`` first (an unavailable
        module raises before any write), the whole list is sent once, and the effective option is
        read back and compared exactly; any mismatch raises so generation cannot proceed with an
        unverified module set. An empty list clears the selection.

        Unlike ``set_vae`` this never *skips* silently: the shared options throttle (a model switch
        just before it) is waited out, and a SafeMode/readiness refusal raises, because a skipped
        write would let Forge load the model without its text encoder (found by the PR-IMG-116 smoke).
        """

        requested = [str(item).strip() for item in modules if str(item or "").strip()]
        return self._write_modules(requested, noun="module", strict=True)

    def _checkpoint_write_permission(self) -> tuple[bool, str | None]:
        return self._await_options_write_allowed()

    def _write_modules(self, requested: list[str], *, noun: str, strict: bool = False) -> bool:
        targets = [self._resolve_module_name(item, noun=noun) for item in requested]
        keys = [_strip_extension(_module_key(item)) for item in targets]
        if len(set(keys)) != len(keys):
            raise ForgeVAEError(f"Duplicate Forge {noun} selection: {requested}")

        if strict:
            can_send, reason = self._await_options_write_allowed()
            if not can_send:
                raise ForgeVAEError(
                    f"Forge {noun} selection was not applied ({reason}); generation must not proceed "
                    "without the required modules."
                )
        else:
            can_send, reason = self._options_can_send()
        if not can_send:
            if reason == "safe_mode":
                logger.warning(
                    "Skipping Forge module write because options writes are disabled (SafeMode); "
                    "target=%s",
                    requested,
                )
            else:
                logger.debug("Skipping Forge module write; reason=%s", reason)
            return False

        self.observed_modules = None  # unknown until the write is read back
        with self._request_context(
            "post",
            "/sdapi/v1/options",
            json={FORGE_MODULES_OPTION: targets},
            timeout=75,  # a module change may reload the model
        ) as response:
            if response is None:
                return False

        observed = self.get_additional_modules()
        observed_keys = sorted(_strip_extension(_module_key(item)) for item in observed or [])
        if observed is None or observed_keys != sorted(keys):
            expected_label = ", ".join(targets) if targets else "Automatic"
            observed_label = ", ".join(observed) if observed else "Automatic"
            raise ForgeVAEError(
                f"Forge did not apply {noun} '{expected_label}' (endpoint reports "
                f"'{observed_label}'); generation must not proceed with an unverified selection."
            )
        logger.info("Set Forge modules to: %s", ", ".join(targets) if targets else "Automatic")
        return True

    def get_additional_modules(self) -> list[str] | None:
        """Effective ``forge_additional_modules`` as file basenames; ``None`` when unreadable."""

        endpoint = "/sdapi/v1/options"
        self.observed_modules = None
        if self._resource_endpoint_on_cooldown(endpoint):
            return None

        with self._request_context("get", endpoint, timeout=10) as response:
            if response is None:
                logger.warning("get_additional_modules: response is None")
                self._mark_resource_endpoint_failed(endpoint)
                return None
            try:
                data = response.json()
            except ValueError as exc:
                logger.error("Failed to parse current Forge module response: %s", exc)
                self._mark_resource_endpoint_failed(endpoint)
                return None

        self._clear_resource_endpoint_failure(endpoint)
        modules = data.get(FORGE_MODULES_OPTION) if isinstance(data, dict) else None
        if not isinstance(modules, list):
            return []  # the manifest keeps "unknown": an answer without the option is not "none"
        names = [os.path.basename(str(item).replace("\\", "/")) for item in modules if item]
        self.observed_modules = list(names)
        return names

    def get_current_vae(self) -> str | None:
        names = self.get_additional_modules()
        if names is None:
            return None
        if not names:
            return "Automatic"
        return names[0] if len(names) == 1 else ", ".join(names)


__all__ = [
    "CONTROLNET_MODELS_ENDPOINT",
    "CONTROLNET_MODULES_ENDPOINT",
    "CONTROLNET_VERSION_ENDPOINT",
    "FORGE_MODULES_OPTION",
    "ForgeVAEError",
    "ForgeWebUIClient",
    "SD_MODULES_ENDPOINT",
    "module_set_key",
    "normalize_sd_modules",
]
