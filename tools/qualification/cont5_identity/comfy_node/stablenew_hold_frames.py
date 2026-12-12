"""CONT-5: hold a clip's start frames through sampling (StableNew's own ComfyUI node).

A patch on one diffusion model: after every prediction the first latent frames of ``denoised`` are
replaced with the clean held latent, in the model's own latent scale.  With flow sampling the held
part of the running latent then stays at ``(1 - sigma) * clean + sigma * noise`` through any number
of passes, without a mask and without noise bookkeeping, and ends equal to the clean latent.  Apply
it to the high-noise and the low-noise model, with the same held latent.

Only the qualification harness loads this file (a copy, in its own ComfyUI).  The file imports
nothing from ComfyUI or torch, so its arithmetic is tested on CPU without either.
"""

from __future__ import annotations

_CATEGORY = "stablenew/qualification"


class HeldFramesRefused(ValueError):
    """The held latent does not fit the clip being sampled; the message says why."""


def _copy(array):
    return array.clone() if hasattr(array, "clone") else array.copy()


def check_held(held) -> None:
    """Refuse a held latent that is not a video latent ``(batch, channels, frames, height, width)``."""

    shape = tuple(getattr(held, "shape", ()))
    if len(shape) != 5:
        raise HeldFramesRefused(
            "hold-frames: the held latent must be a video latent with 5 dimensions "
            f"(batch, channels, frames, height, width); got shape {shape}. "
            "Encode the held pictures as one batch with the clip's own VAE."
        )
    if shape[2] < 1:
        raise HeldFramesRefused("hold-frames: the held latent has no frames")


def check_fit(held, denoised) -> None:
    """Refuse a held latent that does not fit ``denoised`` (the clip being sampled)."""

    check_held(held)
    have, want = tuple(held.shape), tuple(getattr(denoised, "shape", ()))
    if len(want) != 5:
        raise HeldFramesRefused(
            f"hold-frames: the sampled latent is not a video latent (shape {want}); "
            "this node only works on video models"
        )
    if have[1] != want[1]:
        raise HeldFramesRefused(
            f"hold-frames: the held latent has {have[1]} channels and the clip has {want[1]}; "
            "encode the held pictures with the VAE of the model being sampled"
        )
    if have[3:] != want[3:]:
        raise HeldFramesRefused(
            f"hold-frames: the held latent is {have[3]}x{have[4]} and the clip is {want[3]}x{want[4]} "
            "(latent height x width); the held pictures must have the clip's size"
        )
    if have[2] >= want[2]:
        raise HeldFramesRefused(
            f"hold-frames: {have[2]} held latent frames leave nothing to generate "
            f"in a clip of {want[2]}"
        )
    if have[0] != want[0] and have[0] != 1:
        raise HeldFramesRefused(
            f"hold-frames: the held latent has a batch of {have[0]} and the clip a batch of {want[0]}"
        )


def hold(denoised, held):
    """A copy of ``denoised`` whose first frames are ``held`` (already in the model's latent scale)."""

    check_fit(held, denoised)
    out = _copy(denoised)
    if hasattr(held, "to") and hasattr(out, "device"):
        held = held.to(device=out.device, dtype=out.dtype)
    out[:, :, : held.shape[2]] = held
    return out


def post_cfg(held):
    """The hook ComfyUI calls after every prediction; ``held`` is the latent as the VAE encoded it."""

    def apply(args):
        denoised = args["denoised"]
        check_fit(held, denoised)
        return hold(denoised, args["model"].process_latent_in(held))

    return apply


class StableNewHoldStartFrames:
    """``MODEL`` + the held frames' ``LATENT`` to a ``MODEL`` that keeps them."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",), "held": ("LATENT",)}}

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = _CATEGORY

    def apply(self, model, held):
        samples = held.get("samples") if isinstance(held, dict) else None
        if samples is None:
            raise HeldFramesRefused("hold-frames: the held input is not a latent (no 'samples')")
        check_held(samples)
        patched = model.clone()
        patched.set_model_sampler_post_cfg_function(post_cfg(samples))
        return (patched,)


NODE_CLASS_MAPPINGS = {"StableNewHoldStartFrames": StableNewHoldStartFrames}
NODE_DISPLAY_NAME_MAPPINGS = {"StableNewHoldStartFrames": "StableNew hold start frames"}
