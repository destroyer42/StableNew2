"""The plain step choices the PC and the phone offer for Qwen-Image 20B, and what the fast one leaves out."""

from __future__ import annotations

from src.image_backends.comfy_qwen_image_profile import (
    LATEST_QWEN_IMAGE_20B_FP8_PROFILE,
    qwen_image_profile_for_model,
)

#: The first is the profile's default. Seconds a picture: owner-rated test at 1328x1328, December 2026 (8 and 20 steps).
QWEN_IMAGE_20B_STEP_CHOICES: tuple[tuple[int, str], ...] = (
    (8, "Fast (8 steps, about 19 seconds, no negative words)"),
    (20, "Full (20 steps, about 90 seconds, uses negative words)"),
    (40, "Best (40 steps, about 1.8 times as long as 20 steps)"),
)


def step_choices_for_profile(profile_id: str) -> tuple[tuple[int, str], ...]:
    """The step choices of a profile id (a model policy's id); none for every other model."""

    return (
        QWEN_IMAGE_20B_STEP_CHOICES
        if profile_id == LATEST_QWEN_IMAGE_20B_FP8_PROFILE.profile_id
        else ()
    )


def step_choices_for_model(model_name: str | None) -> tuple[tuple[int, str], ...]:
    profile = qwen_image_profile_for_model(model_name)
    return () if profile is None else step_choices_for_profile(profile.profile_id)


def step_choice_note(choices: tuple[tuple[int, str], ...], steps: object) -> str:
    """The line under the chosen step count: what it leaves out, or nothing."""

    fast = LATEST_QWEN_IMAGE_20B_FP8_PROFILE.fast
    if choices != QWEN_IMAGE_20B_STEP_CHOICES or fast is None or steps != fast.steps:
        return ""
    return fast.negative_note


__all__ = [
    "QWEN_IMAGE_20B_STEP_CHOICES",
    "step_choice_note",
    "step_choices_for_model",
    "step_choices_for_profile",
]
