"""QWEN20-STEPS-CHOICE: the two plain step choices the PC and the phone offer for Qwen-Image 20B."""

from __future__ import annotations

from src.image_backends.comfy_qwen_image_profile import (
    QWEN_IMAGE_20B_FP8_PROFILE_V1,
    qwen_image_profile_for_model,
)

#: The first is the profile's default.
QWEN_IMAGE_20B_STEP_CHOICES: tuple[tuple[int, str], ...] = (
    (20, "Fast (20 steps)"),
    (40, "Best (40 steps, about 1.8 times as long)"),
)


def step_choices_for_profile(profile_id: str) -> tuple[tuple[int, str], ...]:
    """The step choices of a profile id (a model policy's id); none for every other model."""

    return (
        QWEN_IMAGE_20B_STEP_CHOICES
        if profile_id == QWEN_IMAGE_20B_FP8_PROFILE_V1.profile_id
        else ()
    )


def step_choices_for_model(model_name: str | None) -> tuple[tuple[int, str], ...]:
    profile = qwen_image_profile_for_model(model_name)
    return () if profile is None else step_choices_for_profile(profile.profile_id)


__all__ = ["QWEN_IMAGE_20B_STEP_CHOICES", "step_choices_for_model", "step_choices_for_profile"]
