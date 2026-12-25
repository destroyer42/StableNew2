"""VIDEO-05A: Stable Video Infinity 2.0 Pro image conditioning for Wan 2.2 I2V (StableNew's own ComfyUI node).

Method and source: Stable Video Infinity, https://github.com/vita-epfl/Stable-Video-Infinity (MIT License, Copyright
(c) 2025 VITA lab at EPFL; branch ``svi_wan22``, ``diffsynth/pipelines/wan_video_svi_pro.py``).  This file is a
re-implementation of that conditioning for ComfyUI, not a copy of it, and no other node pack's code was read or used;
it is licensed under the MIT License, distributed "AS IS" without warranty of any kind.

The rule: the image condition of one segment is, along latent time, the anchor (one latent frame of the original
picture), then the last latent frames of the segment before (the first segment has none), then zeros.  Only latent
frame 0 is marked as given.  The decoded last frame of the previous segment is never used.  ComfyUI normalises
``concat_latent_image`` before the model sees it, so "zeros" is written here as the Wan 2.1 latent mean.  ComfyUI's
``concat_mask`` is inverted by the model, so 0 marks the given frame.

``motion_gain`` is StableNew's own addition, not part of SVI, and unmeasured: 1.0 does nothing; another value scales
how far the carried latents differ from the anchor, leaving each channel's mean difference (overall colour and
brightness) as it was.  ``trim_amount`` is what ``TrimVideoLatent`` removes from the sampler's output so that
``SaveLatent`` keeps only the last ``motion_latent_frames`` for the next segment.
"""

from __future__ import annotations

_CATEGORY = "stablenew/experimental"
_TEMPORAL_COMPRESSION = 4


class SVIProRefused(ValueError):
    """The latents do not fit each other or the length; the message says why."""


def latent_frame_count(length: int) -> int:
    return (length - 1) // _TEMPORAL_COMPRESSION + 1


def _video_latent(latent, what: str):
    samples = latent.get("samples") if isinstance(latent, dict) else None
    if samples is None or len(tuple(getattr(samples, "shape", ()))) != 5 or samples.shape[0] != 1:
        raise SVIProRefused(f"SVI Pro: the {what} must be one video latent (1, C, T, H, W)")
    return samples


def apply_motion_gain(carried, anchor, motion_gain: float):
    """``carried`` with its difference from ``anchor`` scaled; 1.0 returns ``carried`` itself."""

    if motion_gain == 1.0:
        return carried
    difference = carried - anchor
    level = difference.mean(dim=(-2, -1), keepdim=True)
    return carried + (motion_gain - 1.0) * (difference - level)


def concat_frames(anchor, carried, latent_frames: int, zero_latent):
    """``(concat latent, mask)``: anchor, carried frames, then padding; only latent frame 0 is given (mask 0).

    ``zero_latent(shape)`` returns the padding that the model reads as zeros.
    """

    import torch

    _batch, channels, _one, height, width = anchor.shape
    parts = [anchor] if carried is None else [anchor, carried]
    used = sum(part.shape[2] for part in parts)
    if used > latent_frames:
        raise SVIProRefused(
            f"SVI Pro: the length holds {latent_frames} latent frames, too few for the anchor and "
            f"{used - 1} carried frame(s)"
        )
    parts.append(zero_latent((1, channels, latent_frames - used, height, width)).to(anchor))
    mask = torch.ones(
        (1, 1, latent_frames, height, width), device=anchor.device, dtype=anchor.dtype
    )
    mask[:, :, 0] = 0.0
    return torch.cat(parts, dim=2), mask


def carried_frames(prev_samples, anchor, motion_latent_frames: int):
    """The last ``motion_latent_frames`` of the previous segment's latent, on the anchor's device."""

    previous = _video_latent(prev_samples, "previous latent")
    if (previous.shape[1], *previous.shape[3:]) != (anchor.shape[1], *anchor.shape[3:]):
        raise SVIProRefused(
            "SVI Pro: the previous latent has a different channel count or picture size from this clip "
            f"({tuple(previous.shape)} against {tuple(anchor.shape)}); continue at the same size"
        )
    if previous.shape[2] < motion_latent_frames:
        raise SVIProRefused(
            f"SVI Pro: the previous latent holds {previous.shape[2]} frame(s), "
            f"fewer than the {motion_latent_frames} asked for"
        )
    return previous[:, :, -motion_latent_frames:].to(anchor)


def _wan_zero_latent(shape):
    import comfy.latent_formats
    import torch

    return comfy.latent_formats.Wan21().process_out(torch.zeros(shape))


def _with_values(conditioning, values):
    return [[tensor, {**options, **values}] for tensor, options in conditioning]


class StableNewSVIProConditioning:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "positive": ("CONDITIONING",),
                "negative": ("CONDITIONING",),
                "anchor_latent": ("LATENT",),
                "length": ("INT", {"default": 81, "min": 1, "max": 1025, "step": 4}),
                "motion_latent_frames": ("INT", {"default": 1, "min": 1, "max": 16}),
            },
            "optional": {
                "prev_samples": ("LATENT",),
                "motion_gain": ("FLOAT", {"default": 1.0, "min": 0.5, "max": 2.0, "step": 0.05}),
            },
        }

    RETURN_TYPES = ("CONDITIONING", "CONDITIONING", "LATENT", "INT")
    RETURN_NAMES = ("positive", "negative", "latent", "trim_amount")
    FUNCTION = "condition"
    CATEGORY = _CATEGORY

    def condition(
        self,
        positive,
        negative,
        anchor_latent,
        length,
        motion_latent_frames,
        prev_samples=None,
        motion_gain=1.0,
    ):
        import torch

        anchor = _video_latent(anchor_latent, "anchor latent")
        if anchor.shape[2] != 1:
            raise SVIProRefused("SVI Pro: the anchor latent must be one picture (one latent frame)")
        latent_frames = latent_frame_count(int(length))
        keep = int(motion_latent_frames)
        if keep >= latent_frames:
            raise SVIProRefused("SVI Pro: the length is too short to carry that many latent frames")
        carried = None
        if prev_samples is not None:
            carried = carried_frames(prev_samples, anchor, keep)
            carried = apply_motion_gain(carried, anchor, float(motion_gain))
        concat, mask = concat_frames(anchor, carried, latent_frames, _wan_zero_latent)
        values = {"concat_latent_image": concat, "concat_mask": mask}
        empty = torch.zeros(
            (1, anchor.shape[1], latent_frames, anchor.shape[3], anchor.shape[4]),
            device=anchor.device,
        )
        return (
            _with_values(positive, values),
            _with_values(negative, values),
            {"samples": empty},
            latent_frames - keep,
        )


NODE_CLASS_MAPPINGS = {"StableNewSVIProConditioning": StableNewSVIProConditioning}
NODE_DISPLAY_NAME_MAPPINGS = {"StableNewSVIProConditioning": "StableNew SVI 2.0 Pro conditioning"}
