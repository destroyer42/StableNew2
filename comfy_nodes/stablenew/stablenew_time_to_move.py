"""VIDEO-10A: Time-to-Move dual-clock denoising for Wan (StableNew's own ComfyUI node).

Method: Singer, Rotstein, Mann, Kimmel and Litany, "Time-to-Move: Training-Free Motion Controlled Video Generation via
Dual-Clock Denoising" (arXiv 2511.08633).  Source and licence: https://github.com/time-to-move/TTM (Apache License 2.0;
``pipelines/wan_pipeline.py`` is "Copyright 2025 Noam Rotstein", adapted from Hugging Face Diffusers, also Apache-2.0).
This file is a re-implementation of the method as a ComfyUI model patch, not a copy of that code; it is licensed under
the Apache License, Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0), distributed "AS IS" without warranties
or conditions of any kind.

The paper's rule: a rough "drag" video (a cut-out pasted along a path) and a per-frame mask of the moving region are
encoded as a reference latent ``ref``.  Denoising is then started from the reference noised to the current level.  Two
clocks decide how long the reference rules: outside the mask it rules only until ``weak`` (the background then
denoises freely), inside the mask until ``strong``, which is later in the run (the subject keeps following the drag
longer).  Past ``strong`` both regions are free.

Here the rule is applied in the model's sampler hook instead of by skipping steps: while the held region is on the
reference, the prediction ``denoised`` is replaced with ``ref`` there.  With flow sampling and a first-order sampler
(euler, as the A14B graph uses) the running latent then stays on ``(1 - sigma) * ref + sigma * noise`` with the
sampler's own noise, which is the paper's "re-noise the reference to the next level" without noise bookkeeping (the
same device as stablenew_hold_frames.py).  Other samplers approximate it.  ``weak`` and ``strong`` are sigmas
(in thousandths), not step numbers, so the high-noise and the low-noise expert read the same clocks; use the same
values on both.  Sigma above ``weak``: whole frame on the reference.  Between ``weak`` and ``strong``: only the mask.
Below ``strong``: nothing is replaced.  ``strong`` 0 holds the mask to the end.  Not measured on Wan 2.2 A14B 4-step.
"""

from __future__ import annotations

_CATEGORY = "stablenew/experimental"
_TEMPORAL_COMPRESSION = 4


class TimeToMoveRefused(ValueError):
    """The inputs do not fit each other or the model; the message says why."""


def clock_weight(sigma: float, weak: float, strong: float) -> str:
    """Which region the reference rules at ``sigma``: ``"all"``, ``"mask"`` or ``"none"``."""

    if sigma > weak:
        return "all"
    return "mask" if sigma > strong else "none"


def check_clocks(weak_milli: int, strong_milli: int) -> tuple[float, float]:
    """The two clocks as sigmas; the background clock must not outlast the subject's."""

    if not 0 <= strong_milli <= weak_milli <= 1000:
        raise TimeToMoveRefused(
            f"time-to-move: need 0 <= strong ({strong_milli}) <= weak ({weak_milli}) <= 1000 (thousandths of sigma)"
        )
    return weak_milli / 1000.0, strong_milli / 1000.0


def latent_mask(mask, latent_frames: int, height: int, width: int):
    """A pixel mask ``(frames, H, W)`` as a 0/1 latent mask ``(1, 1, latent_frames, height, width)``.

    As in the reference code: keep frame 0, then every fourth frame from frame 1; nearest-neighbour in space;
    binarised at 0.5.  Works on a torch tensor or a numpy array.
    """

    shape = tuple(getattr(mask, "shape", ()))
    if len(shape) != 3:
        raise TimeToMoveRefused(
            f"time-to-move: the mask must be (frames, height, width); got shape {shape}"
        )
    frames = shape[0]
    if frames != (latent_frames - 1) * _TEMPORAL_COMPRESSION + 1:
        raise TimeToMoveRefused(
            f"time-to-move: {frames} mask frames do not match {latent_frames} latent frames "
            f"({(latent_frames - 1) * _TEMPORAL_COMPRESSION + 1} frames expected)"
        )
    picks = [0] + [1 + _TEMPORAL_COMPRESSION * i for i in range(latent_frames - 1)]
    rows = [min(shape[1] - 1, i * shape[1] // height) for i in range(height)]
    cols = [min(shape[2] - 1, i * shape[2] // width) for i in range(width)]
    held = (mask[picks][:, rows][:, :, cols] > 0.5)[None, None]
    return held.to(mask.dtype) if hasattr(held, "to") else held.astype("float32")


def check_fit(reference, denoised, lmask) -> None:
    """Refuse a reference or mask that does not fit ``denoised`` (the clip being sampled)."""

    have, want = tuple(getattr(reference, "shape", ())), tuple(getattr(denoised, "shape", ()))
    if len(want) != 5 or len(have) != 5:
        raise TimeToMoveRefused(
            f"time-to-move: video latents have 5 dimensions; got {have} and {want}"
        )
    if have[1:] != want[1:]:
        raise TimeToMoveRefused(
            f"time-to-move: the reference latent {have[1:]} must match the clip {want[1:]} "
            "(channels, frames, height, width): encode the drag video at the clip's size and length"
        )
    if tuple(lmask.shape[2:]) != want[2:]:
        raise TimeToMoveRefused(
            f"time-to-move: the mask {tuple(lmask.shape[2:])} does not match the clip {want[2:]}"
        )


def blend(denoised, reference, lmask, region: str):
    """``denoised`` with the reference put in for the held region (``"all"``, ``"mask"`` or ``"none"``)."""

    if region == "none":
        return denoised
    if hasattr(reference, "to") and hasattr(denoised, "device"):
        reference = reference.to(device=denoised.device, dtype=denoised.dtype)
        lmask = lmask.to(device=denoised.device, dtype=denoised.dtype)
    if region == "all":
        lmask = lmask * 0 + 1
    return denoised * (1 - lmask) + reference * lmask


def post_cfg(reference, lmask, weak: float, strong: float):
    """The hook ComfyUI calls after every prediction; ``reference`` is the latent as the VAE encoded it."""

    def apply(args):
        denoised, sigma = args["denoised"], args["sigma"]
        region = clock_weight(
            float(sigma.max()) if hasattr(sigma, "max") else float(sigma), weak, strong
        )
        if region == "none":
            return denoised
        ref = args["model"].process_latent_in(reference)
        check_fit(ref, denoised, lmask)
        return blend(denoised, ref, lmask, region)

    return apply


class StableNewTimeToMove:
    """``MODEL`` + the drag video's ``LATENT`` + its ``MASK`` to a ``MODEL`` that follows them (dual clock)."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "reference": ("LATENT",),
                "mask": ("MASK",),
                "weak_sigma_milli": ("INT", {"default": 990, "min": 0, "max": 1000}),
                "strong_sigma_milli": ("INT", {"default": 900, "min": 0, "max": 1000}),
            }
        }

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = _CATEGORY

    def apply(self, model, reference, mask, weak_sigma_milli, strong_sigma_milli):
        samples = reference.get("samples") if isinstance(reference, dict) else None
        if samples is None or len(tuple(getattr(samples, "shape", ()))) != 5:
            raise TimeToMoveRefused(
                "time-to-move: the reference must be a video latent (5 dimensions)"
            )
        weak, strong = check_clocks(int(weak_sigma_milli), int(strong_sigma_milli))
        lmask = latent_mask(mask, samples.shape[2], samples.shape[3], samples.shape[4])
        patched = model.clone()
        patched.set_model_sampler_post_cfg_function(post_cfg(samples, lmask, weak, strong))
        return (patched,)


NODE_CLASS_MAPPINGS = {"StableNewTimeToMove": StableNewTimeToMove}
NODE_DISPLAY_NAME_MAPPINGS = {"StableNewTimeToMove": "StableNew Time-to-Move (dual clock)"}
