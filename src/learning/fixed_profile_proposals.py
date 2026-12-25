"""Tests for models whose settings a profile fixes, over only what that profile allows (NEXT-TEST-FIXED).

A profile answers two questions here: which step counts it runs, and whether it takes a LoRA. Nothing is read from the
model's name, and nothing is offered that the profile's own check refuses. When no setting can vary, the plan carries
one plain sentence that says so. These models make one picture per job, so a test repeats one comparison over a fixed
list of seeds: one proposal per seed, each with one picture per value.

No discovery beyond the pickers' own installed-model check, no saving, no queueing, and no profile, default or recipe is ever changed.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from src.generation_profiles.identity import ResolvedModel
from src.image_backends.exact_model_profile import resolve_model_profile
from src.image_backends.model_policy import ControlMode, ModelPolicy
from src.utils.checkpoint_identity import checkpoint_key

#: The same seeds every time, so a finished pair is recognised and the next seed is offered.
TEST_SEEDS = (42, 43, 44, 45, 46, 47)
#: Marks a proposal of this module: its position in ``TEST_SEEDS``.
SEED_INDEX = "fixed_profile_seed_index"
_NAMES = {
    "sampler": "sampler",
    "scheduler": "scheduler",
    "steps": "steps",
    "cfg_scale": "CFG",
}


def fixed_profile(target: ResolvedModel) -> Any | None:
    """The profile that fixes this model's settings, or ``None`` for a model without one."""

    policy = target.policy
    if not policy.qualified or not policy.profile_ref:
        return None
    return resolve_model_profile({"image": {"model_profile": dict(policy.profile_ref)}})


def offered_by_own_runtime(model: str) -> bool:
    """The model pickers add these beside the WebUI's list, which is all Learning is handed (local files only)."""

    from src.image_backends.model_backend_routing import offered_backend_models

    return checkpoint_key(model) in {checkpoint_key(name) for _, name in offered_backend_models()}


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def fixed_reason(policy: ModelPolicy) -> str:
    """One plain sentence: what is fixed, what may still change, and why that gives no test here."""

    fixed = [
        label
        for name, label in _NAMES.items()
        if policy.control(name, "txt2img").mode is not ControlMode.CONFIGURABLE
    ]
    start = (
        f"This model's profile fixes its {_join(fixed)}"
        if fixed
        else "This model's profile sets its own recipe"
    )
    if policy.control("steps", "txt2img").mode is ControlMode.CONFIGURABLE:
        return f"{start}; its step count can be compared."
    if policy.feature("lora", "txt2img").supported:
        return (
            f"{start}, so there is no setting to compare; it does take a LoRA, but this list cannot plan "
            "a LoRA weight test yet."
        )
    return f"{start}; only the seed and the prompt can change, so there is no setting to compare."


def unprofiled_reason(policy: ModelPolicy) -> str:
    if policy.refusal:
        return (
            "This model has not been tested here. It can be tried (Queue runs it, with a warning), but "
            "there is no tested profile to plan a controlled test from."
        )
    return (
        "StableNew has no tested profile for this kind of model, so it cannot plan a controlled "
        "test for it."
    )


def step_values(target: ResolvedModel) -> tuple[int, ...]:
    """The profile's default step count and what to compare it with; empty when its step count is fixed.

    A profile that lists its step counts gets all of them. One that gives a range gets its default and twice that.
    """

    profile = fixed_profile(target)
    control = target.policy.control("steps", "txt2img")
    if profile is None or control.mode is not ControlMode.CONFIGURABLE:
        return ()
    if control.allowed:
        values = tuple(control.allowed)[:4]
    elif fast := getattr(profile, "fast", None):
        values = (fast.steps, fast.steps_without)
    else:
        default, limits = getattr(profile, "steps", None), getattr(profile, "steps_range", None)
        if type(default) is not int or not limits:
            return ()
        values = (default, min(default * 2, limits[1]))
        if not all(limits[0] <= value <= limits[1] for value in values):
            return ()
    return values if len(set(values)) == len(values) >= 2 else ()


def project_baseline(baseline: dict[str, Any], target: ResolvedModel) -> dict[str, Any]:
    """Put the profile's own values into an isolated planning copy (in place); other models are untouched."""

    profile = fixed_profile(target)
    if profile is None:
        return baseline
    policy, section = target.policy, baseline["txt2img"]
    for name, key in (
        ("sampler", "sampler_name"),
        ("scheduler", "scheduler"),
        ("cfg_scale", "cfg_scale"),
    ):
        control = policy.control(name, "txt2img")
        if control.mode is ControlMode.FIXED:
            section[key] = copy.deepcopy(control.value)
    values = step_values(target)
    steps = values[0] if values else policy.control("steps", "txt2img").value
    if steps is not None:
        section["steps"] = steps
    section["vae"] = ""
    name = getattr(profile, "model_name", "")
    if policy.exact_identity_authority and name:
        section["model"] = name  # the identity's display name is a label, not a file
    geometry = policy.control("geometry", "txt2img")
    sizes = tuple(geometry.allowed or geometry.offered)
    if sizes and (section.get("width"), section.get("height")) not in sizes:
        section["width"], section["height"] = sizes[0]
    baseline["backend_options"] = {
        "image": {
            "backend_id": policy.required_backend or policy.allowed_backends[0],
            "model_profile": dict(policy.profile_ref or {}),
        }
    }
    return baseline


def step_documents(
    target: ResolvedModel, baseline: Mapping[str, Any], problems: list[str]
) -> list[dict[str, Any]]:
    """One steps comparison per seed. ``problems`` are the caller's inventory findings; they block every one."""

    values = step_values(target)
    documents = []
    for index, seed in enumerate(TEST_SEEDS if values else ()):
        shown = " or ".join(str(value) for value in values)
        question = f"Which looks better at the same seed and prompt: {shown} steps?"
        documents.append(
            {
                "priority": "P1" if index == 0 else "P2",
                "priority_reason": (
                    f"This model's profile allows more than one step count. Seed {index + 1} of "
                    f"{len(TEST_SEEDS)}; judge the steps over all of them, not on one."
                ),
                "variable": "steps",
                "values": list(values),
                "images_per_value": 1,
                "expected_images": len(values),
                "status": "blocked" if problems else "draft",
                "blocked_reasons": list(problems),
                "objective": question,
                "hypothesis": question,
                "baseline": copy.deepcopy(dict(baseline)),
                "held_constant": "Prompt, model, LoRAs, seed and every setting except steps.",
                "prompt": "",
                "negative_prompt": "",
                "seed_policy": {
                    "policy": "requested_seed_with_backend_observed_vector",
                    "requested_base_seed": seed,
                    "requested_sample_count": 1,
                    "subseed_strength": 0.0,
                    "requested_subseed": None,
                },
                "estimated_work": {
                    "images": len(values),
                    "denoising_steps": sum(values),
                    "seconds": None,
                },
                SEED_INDEX: index,
            }
        )
    return documents
