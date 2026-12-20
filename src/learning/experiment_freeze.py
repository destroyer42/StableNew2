"""Immutable controlled-experiment seed policy helpers.

This module owns the experiment-level facts that must be resolved once during
Build Preview and then reused by every immutable NJR in that experiment.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import secrets
from collections.abc import Callable, Mapping
from typing import Any

from src.pipeline.resolution_layer import (
    MATRIX_TOKEN_RE,
    UnifiedPromptResolver,
    pack_prompt_intent_to_dict,
    render_pack_intent,
    resolve_pack_intent,
)
from src.promptpacks.storage import (
    PromptPackFormatError,
    load_prompt_pack_document,
    prompt_pack_row_by_index,
)
from src.utils.prompt_pack_utils import get_matrix_slots_dict

_MAX_A1111_SEED = (2**32) - 1


def describe_matrix_freeze(metadata: Mapping[str, Any]) -> str:
    """Describe the controlled Matrix choice captured by Build Preview."""
    if not bool(metadata.get("matrix_used")):
        return ""
    vector = dict(metadata.get("matrix_values") or {})
    rendered = ", ".join(f"{name}={value}" for name, value in vector.items())
    total = max(1, int(metadata.get("matrix_combination_total", 1) or 1))
    source_mode = str(metadata.get("matrix_source_mode") or "sequential").strip().lower()
    prefix = (
        "PromptPack Matrix mode is Random; this controlled experiment froze"
        if source_mode == "random"
        else "This controlled experiment froze"
    )
    return f"{prefix} canonical combination 1/{total}: {rendered}."


def freeze_prompt_pack_source(
    prompt_source: Mapping[str, Any],
    *,
    global_negative: str = "",
    structured: bool = False,
    apply_global_negative: bool = True,
    include_selected_negative: bool = True,
) -> dict[str, Any]:
    """Resolve one row/vector; selected negative can be an independent input.

    Ordinary Learning disables that input because its UI text projects the row
    already loaded here. Preserve the selected metadata for display either way.
    """
    source = dict(prompt_source or {})
    if str(source.get("prompt_source") or "") != "pack":
        return source
    pack_path = str(source.get("selected_prompt_pack_path") or "").strip()
    if not pack_path:
        if not str(source.get("selected_prompt_pack_name") or "").strip():
            # Pre-LEARN-300 saved sessions did not persist Pack identity.
            # Preserve their frozen prompt; the designer cannot create a new
            # Pack-backed experiment without a path.
            return source
        raise ValueError("Selected PromptPack path is unavailable for deterministic freeze")
    try:
        document = load_prompt_pack_document(pack_path)
        row = prompt_pack_row_by_index(document, int(source.get("selected_prompt_index", 0) or 0))
    except (OSError, PromptPackFormatError, ValueError) as exc:
        raise ValueError(f"Selected PromptPack cannot be frozen: {exc}") from exc
    from src.conditioning.controlnet import enabled

    if enabled(getattr(row, "controlnet_units", None)):
        raise ValueError(
            "Selected PromptPack row has ControlNet units, which Learning experiments and Model Comparison do not support."
        )
    conditioning = getattr(row, "conditioning", None)
    if conditioning is not None and not (
        isinstance(conditioning, Mapping) and conditioning.get("enabled") is False
    ):
        # Learning/Model Comparison freeze prompt text only; running this row would silently drop its structural
        # conditioning, so it is refused rather than producing images that ignore the selected pose.
        raise ValueError(
            "Selected PromptPack row has OpenPose conditioning, which Learning experiments and Model Comparison "
            "do not support. Choose a row without it, or disable its OpenPose conditioning in the PromptPack editor."
        )
    matrix_config = dict(document.get("pack_data", {}).get("matrix", {}) or {})
    mode = str(matrix_config.get("mode") or "sequential")
    referenced = list(
        dict.fromkeys(
            match.group(1).strip()
            for text in (row.quality_line, row.subject_template)
            for match in MATRIX_TOKEN_RE.finditer(str(text or ""))
        )
    )
    all_slots = get_matrix_slots_dict(document)
    configured_slots = {
        str(slot.get("name") or "").strip(): list(slot.get("values") or [])
        for slot in list(matrix_config.get("slots") or [])
        if isinstance(slot, dict) and str(slot.get("name") or "").strip()
    }
    slots: dict[str, list[str]] = {}
    for name in referenced:
        values = list(all_slots.get(name) or configured_slots.get(name) or [])
        if not values:
            raise ValueError(
                "Cannot build experiment: selected prompt uses "
                f"[[{name}]], but Matrix slot '{name}' has no values. "
                "Add a value or choose Custom/Current prompt."
            )
        slots[name] = values
    vector: dict[str, str] = {}
    if slots:
        names = list(slots)
        choices = [slots[name] for name in names]
        if any(not values for values in choices):
            raise ValueError("PromptPack Matrix contains an unresolved empty slot")
        vector = dict(zip(names, next(itertools.product(*choices)), strict=True))
    resolver = resolve_pack_intent if structured else UnifiedPromptResolver().resolve_from_pack
    resolved = resolver(
        pack_row=row,
        matrix_slot_values=vector,
        pack_negative=(
            str(source.get("selected_prompt_negative_text") or "")
            if include_selected_negative and not structured
            else ""
        ),
        global_negative=global_negative,
        apply_global_negative=apply_global_negative,
    )
    resolution = render_pack_intent(resolved) if structured else resolved
    if structured:
        serialized = pack_prompt_intent_to_dict(resolved)
        source["source_intent"] = serialized
        source["source_intent_sha256"] = hashlib.sha256(
            json.dumps(
                serialized,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
    total = 1
    for values in slots.values():
        total *= len(values)
    source.update(
        {
            "matrix_source_mode": mode,
            "matrix_referenced_variables": referenced,
            "matrix_used": bool(referenced),
            "matrix_freeze_policy": "first_canonical_required_slots" if referenced else "unused",
            "matrix_values": vector,
            "matrix_combination_index": 1 if slots else 0,
            "matrix_combination_total": total if slots else 0,
            "rendered_positive_prompt": resolution.positive,
            "rendered_negative_prompt": resolution.negative,
            "selected_prompt_loras": [
                {"name": name, "weight": weight} for name, weight in resolution.lora_tags
            ],
        }
    )
    return source


def _valid_seed(value: Any) -> int | None:
    try:
        seed = int(value)
    except (TypeError, ValueError):
        return None
    return seed if 0 <= seed <= _MAX_A1111_SEED else None


def freeze_seed_policy(
    baseline_config: Mapping[str, Any],
    images_per_value: int,
    *,
    preserved_policy: Mapping[str, Any] | None = None,
    seed_supplier: Callable[[int], int] | None = None,
) -> dict[str, Any]:
    """Resolve one concrete, immutable seed/subseed vector for an experiment."""

    count = max(1, int(images_per_value or 1))
    txt2img = baseline_config.get("txt2img", {})
    txt2img = dict(txt2img) if isinstance(txt2img, Mapping) else {}
    preserved = dict(preserved_policy or {})

    requested_base = _valid_seed(preserved.get("requested_base_seed"))

    configured_seed = _valid_seed(txt2img.get("seed"))
    supplier = seed_supplier or (lambda upper: secrets.randbelow(upper + 1))
    if requested_base is None:
        requested_base = configured_seed
        if requested_base is None:
            requested_base = int(supplier(_MAX_A1111_SEED))

    try:
        subseed_strength = float(txt2img.get("subseed_strength", 0.0) or 0.0)
    except (TypeError, ValueError):
        subseed_strength = 0.0
    configured_subseed = _valid_seed(txt2img.get("subseed"))
    requested_subseed: int | None = None
    if subseed_strength > 0:
        requested_subseed = _valid_seed(preserved.get("requested_subseed"))
        if requested_subseed is None:
            requested_subseed = configured_subseed
        if requested_subseed is None:
            requested_subseed = int(supplier(_MAX_A1111_SEED))

    return {
        "policy": "requested_seed_with_backend_observed_vector",
        "requested_base_seed": requested_base,
        "requested_sample_count": count,
        "subseed_strength": subseed_strength,
        "requested_subseed": requested_subseed,
    }


def apply_frozen_seed_policy(config: dict[str, Any], policy: Mapping[str, Any]) -> None:
    """Apply frozen requested seed inputs to an isolated execution config."""

    section = config.setdefault("txt2img", {})
    if not isinstance(section, dict):
        raise ValueError("txt2img config must be an object for controlled experiments")
    requested_seed = _valid_seed(policy.get("requested_base_seed"))
    if requested_seed is None:
        raise ValueError("controlled experiment has no frozen requested seed")
    section["seed"] = requested_seed
    if float(policy.get("subseed_strength", 0.0) or 0.0) > 0:
        requested_subseed = _valid_seed(policy.get("requested_subseed"))
        if requested_subseed is None:
            raise ValueError("controlled experiment has no frozen requested subseed")
        section["subseed"] = requested_subseed


#: A second-seed arm of a fix-strength study uses the source's frozen seed plus this offset (ADS-1 harness constant).
SECOND_SEED_OFFSET = 1_000_003


def freeze_source_seeds(
    source_digests: Mapping[str, str],
    *,
    preserved: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, int]]:
    """One concrete seed per source picture, plus its second seed, resolved once at Build Preview.

    ``source_digests`` maps a source id to the sha256 of its file. A seed given in ``preserved`` (a rebuild of the
    same study) is kept; otherwise it derives from the digest, so the same picture always gets the same seeds. The
    base seed leaves room for the offset, so the second seed is always a valid seed too.
    """

    room = _MAX_A1111_SEED - SECOND_SEED_OFFSET
    frozen: dict[str, dict[str, int]] = {}
    for source_id, sha in source_digests.items():
        kept = _valid_seed((preserved or {}).get(source_id, {}).get("seed"))
        if kept is not None and kept <= room:
            base = kept
        else:
            try:
                base = int(str(sha)[:8], 16) % (2**31 - SECOND_SEED_OFFSET - 1)
            except ValueError as exc:
                raise ValueError(
                    f"source {source_id!r} has no usable digest to derive a seed from"
                ) from exc
        frozen[str(source_id)] = {"seed": base, "second_seed": base + SECOND_SEED_OFFSET}
    return frozen


def apply_source_seed(
    config: dict[str, Any], seeds: Mapping[str, Any], *, second: bool = False
) -> int:
    """Write one source's frozen seed (or its second seed) into an isolated execution config; returns it."""

    value = _valid_seed(seeds.get("second_seed" if second else "seed"))
    if value is None:
        raise ValueError("fix-strength source has no frozen seed")
    section = config.setdefault("txt2img", {})
    if not isinstance(section, dict):
        raise ValueError("txt2img config must be an object for controlled experiments")
    section["seed"] = value
    return value


def normalize_actual_seed_vector(value: Any) -> list[int]:
    """Return a concrete backend vector, or an empty vector when unavailable."""

    if not isinstance(value, (list, tuple)):
        return []
    normalized = [_valid_seed(item) for item in value]
    return (
        [int(item) for item in normalized] if all(item is not None for item in normalized) else []
    )


def seed_vector_matches(
    policy: Mapping[str, Any], actual_seeds: Any, actual_subseeds: Any = None
) -> bool:
    """Compare backend readback to an already-established observed vector."""

    expected = normalize_actual_seed_vector(policy.get("observed_seed_vector"))
    actual = normalize_actual_seed_vector(actual_seeds)
    if not expected or actual != expected:
        return False
    if float(policy.get("subseed_strength", 0.0) or 0.0) <= 0:
        return True
    return normalize_actual_seed_vector(actual_subseeds) == normalize_actual_seed_vector(
        policy.get("observed_subseed_vector")
    )
