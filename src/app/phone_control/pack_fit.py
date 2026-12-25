"""PMF-1: the ``pack_fit`` section, what each pack says for each model family the PC has (design sections 6 and 9).

The families are those of the PC's visible checkpoints, each read through the checkpoint's own ``ModelPolicy`` (the
first by name stands for its family); a checkpoint StableNew cannot identify adds none, so the phone lists it under "Not
identified" and shows every pack as it is. The marks come from ``pack_model_fit``, the same function the PC's pack list
reads, so phone and PC cannot disagree. Reasons are plain text without paths. Nothing here writes a pack.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from src.app.review_gateway_protocol import encode_json
from src.image_backends.model_policy import FAMILY_UNKNOWN, ModelPolicy
from src.prompting.pack_model_fit import PackFit, pack_model_fit
from src.prompting.prompt_compatibility import target_is_unverified

log = logging.getLogger(__name__)

MAX_MODELS = 12
MAX_CHECKPOINTS = 200
MAX_REASONS = 2
REASON_CHARS = 160
_BODY_BYTES = 60 * 1024 - 1024
#: Fits already worked out, by pack digest, checkpoint and policy identity: the files are read every minute, rarely
#: changed. They hold for one state of the LoRA evidence only (``_evidence_seen``).
_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}
_CACHE_SIZE = 4000
_EVIDENCE: list[Any] = [None]


def _policy_key(policy: ModelPolicy) -> tuple[Any, ...]:
    return (policy.policy_id, policy.family, policy.evidence, repr(policy.profile_ref))


def family_policies(names: Sequence[str], resolve: Any) -> list[tuple[str, ModelPolicy, str]]:
    """``(family, policy, checkpoint)`` for each identified family among ``names``, the first checkpoint by name."""

    found: dict[str, tuple[str, ModelPolicy, str]] = {}
    for name in sorted(names, key=str.casefold)[:MAX_CHECKPOINTS]:
        try:
            policy = resolve(name)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            LookupError,
            AttributeError,
            RuntimeError,
            ImportError,
        ) as error:  # a checkpoint that cannot be read adds no family
            log.debug("No policy for a checkpoint (%s)", type(error).__name__)
            continue
        family = str(policy.family or "")
        if (
            family
            and family != FAMILY_UNKNOWN
            and (policy.qualified or not target_is_unverified(policy))
            and family not in found
        ):
            found[family] = (family, policy, name)
        if len(found) >= MAX_MODELS:
            break
    return list(found.values())


def shown_fit(fit: PackFit) -> dict[str, Any]:
    """The fit as the phone gets it: reasons as one line each, without drive or share paths, cut short."""

    from src.app.phone_control.sections_packs import plain

    found = fit.to_dict()
    if fit.reasons:
        found["reasons"] = [plain(reason)[:REASON_CHARS] for reason in fit.reasons[:MAX_REASONS]]
    return found


def _evidence_seen(resolver: Any) -> None:
    """Drops every kept fit once a LoRA was added, removed or identified, or another resolver answers."""

    read = getattr(resolver, "evidence", None)
    evidence = read() if callable(read) else resolver
    if evidence is not _EVIDENCE[0]:
        _CACHE.clear()
        _EVIDENCE[0] = evidence


def pack_fits(
    pack: Any,
    models: Sequence[tuple[str, ModelPolicy, str]],
    backend_id: str | None,
    resolver: Any,
    negatives: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    fits: dict[str, Any] = {}
    _evidence_seen(resolver)
    for family, policy, checkpoint in models:
        words = dict(negatives or {})
        key = (
            pack.digest,
            checkpoint,
            _policy_key(policy),
            backend_id,
            tuple(sorted(words.items())),
        )
        found = _CACHE.get(key)
        if found is None:
            fit = pack_model_fit(
                pack.rows,
                policy,
                written_for=pack.written_for,
                preset_data=pack.preset if isinstance(pack.preset, Mapping) else None,
                matrix=pack.matrix,
                model_name=checkpoint,
                backend_id=backend_id,
                lora_resolver=resolver,
                **words,
            )
            found = shown_fit(fit)
            if len(_CACHE) >= _CACHE_SIZE:
                _CACHE.clear()
            _CACHE[key] = found
        fits[family] = found
    return fits


def _negatives(context: Any) -> dict[str, str]:
    """The PC's global negative and default negative, which a new job adds around a pack's own."""

    from src.prompting.pack_target_readiness import job_negatives
    from src.utils.config import ConfigManager

    try:
        policy = context.host.global_prompt_policy()
        switch = {"enabled": policy["negative_enabled"], "text": policy["negative_text"]}
        return job_negatives(ConfigManager(), switch)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as error:
        log.debug("No global negative for the pack marks (%s)", type(error).__name__)
        return {}


def _checkpoints(context: Any) -> list[str]:
    from src.assets.hidden_checkpoints import visible_checkpoints
    from src.pipeline.site_create_settings import option_names

    try:
        resources = context.host.gateway_resources()
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        LookupError,
        AttributeError,
        RuntimeError,
        ImportError,
    ) as error:  # without the backend's lists there is no model to fit to
        log.debug("No model list for the pack marks (%s)", type(error).__name__)
        return []
    return [str(name) for name in visible_checkpoints(option_names(resources, "model"))]


def _resolver() -> Any:
    try:
        from src.image_backends.forge_klein_lora import RegistryLoraResolver

        return RegistryLoraResolver(cache_only=True)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        LookupError,
        AttributeError,
        RuntimeError,
        ImportError,
    ) as error:  # without LoRA evidence a LoRA is "not checked", never guessed
        log.debug("No LoRA evidence for the pack marks (%s)", type(error).__name__)
        return None


def _resolve(name: str) -> ModelPolicy:
    from src.image_backends.model_policy import RegistryFamilyLookup, resolve_model_policy

    return resolve_model_policy(name, family_lookup=RegistryFamilyLookup())


def fit_body(
    context: Any, packs: Sequence[Any], resolve: Any = None, resolver: Any = None
) -> tuple[dict[str, Any], bool]:
    """``({models, packs}, truncated)``: packs go from the end until the body fits one section."""

    if context.host is None:
        return {"models": [], "packs": []}, False
    from src.image_backends.image_backend_types import new_job_image_backend_id

    models = family_policies(_checkpoints(context), resolve or _resolve)
    backends = {model[2]: new_job_image_backend_id(model[2]) for model in models}
    lora = resolver if resolver is not None else (_resolver() if models else None)
    negatives = _negatives(context) if models else {}
    listed = [
        {
            "id": pack.id,
            "digest": pack.digest,
            "fits": {
                family: found
                for model in models
                for family, found in pack_fits(
                    pack, [model], backends[model[2]], lora, negatives
                ).items()
            },
        }
        for pack in packs
    ]
    body = {
        "models": [
            {"id": family, "label": str(policy.display_name or family)[:60]}
            for family, policy, _ in models
        ],
        "packs": listed,
    }
    truncated = False
    while listed and len(encode_json(body)) > _BODY_BYTES:
        listed.pop()
        truncated = True
    return body, truncated


def without_size_offers(body: dict[str, Any]) -> dict[str, Any]:
    """The same body for a gateway that does not know ``size_offer``; the marks read from the cache stay as they are."""

    packs = [
        {
            **pack,
            "fits": {
                family: {key: value for key, value in fit.items() if key != "size_offer"}
                for family, fit in pack["fits"].items()
            },
        }
        for pack in body["packs"]
    ]
    return {**body, "packs": packs}


__all__ = ["family_policies", "fit_body", "pack_fits", "shown_fit", "without_size_offers"]
