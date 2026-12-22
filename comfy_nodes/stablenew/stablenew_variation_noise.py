"""COMFY-SDXL-SEED: variation seed and seed resize for SDXL pictures (StableNew's own ComfyUI node).

Written from the method as Forge/AUTOMATIC1111 document and behave it (variation seed: spherical interpolation between
the noise of two seeds; seed resize: the noise of the other size pasted over the centre of this size's noise), not a
copy of their code; licensed under the Apache License, Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0),
distributed "AS IS" without warranties or conditions of any kind.

``KSampler`` with one difference: the starting noise.  Noise is drawn on the CPU, as ``KSampler`` draws it, which is
Forge's ``randn_source = CPU``.  Forge's ``GPU`` and ``NV`` sources give other noise for the same seed.

Two Forge behaviours are kept on purpose so the same settings mean the same thing: the interpolation normalises along
the latent's height axis (not over the whole tensor), and nearly identical noises are mixed linearly with the weights
the other way round.
"""

from __future__ import annotations

_CATEGORY = "stablenew/sampling"
_LATENT_SCALE = 8


class VariationRefused(ValueError):
    """The request cannot be drawn; the message says why."""


def slerp(xp, strength: float, low, high):
    """Interpolate two noises of shape ``(channels, height, width)``; ``xp`` is ``torch`` or ``numpy``."""

    low_unit = low / (((low * low).sum(1)) ** 0.5)[:, None]
    high_unit = high / (((high * high).sum(1)) ** 0.5)[:, None]
    dot = (low_unit * high_unit).sum(1)
    if dot.mean() > 0.9995:
        return low * strength + high * (1 - strength)
    omega = xp.arccos(dot)
    so = xp.sin(omega)
    return (xp.sin((1.0 - strength) * omega) / so)[:, None] * low + (xp.sin(strength * omega) / so)[
        :, None
    ] * high


def paste_centre(target, source):
    """Put ``source`` over the centre of ``target`` (both ``(c, h, w)``), cropping what does not fit; in place."""

    dx = (target.shape[2] - source.shape[2]) // 2
    dy = (target.shape[1] - source.shape[1]) // 2
    width = source.shape[2] if dx >= 0 else source.shape[2] + 2 * dx
    height = source.shape[1] if dy >= 0 else source.shape[1] + 2 * dy
    to_x, to_y = max(dx, 0), max(dy, 0)
    from_x, from_y = max(-dx, 0), max(-dy, 0)
    target[:, to_y : to_y + height, to_x : to_x + width] = source[
        :, from_y : from_y + height, from_x : from_x + width
    ]
    return target


def initial_noise(xp, draw, shape, seed, subseed, strength, resize_from_h, resize_from_w):
    """One picture's noise ``(c, h, w)``.  ``draw(seed, shape)`` returns a seed's first normal tensor of ``shape``.

    ``resize_from_h`` / ``resize_from_w`` are pixels and apply only when both are positive; they apply at strength 0 too.
    """

    channels, height, width = shape
    resized = resize_from_h > 0 and resize_from_w > 0
    noise_shape = (
        (channels, resize_from_h // _LATENT_SCALE, resize_from_w // _LATENT_SCALE)
        if resized
        else (channels, height, width)
    )
    if min(noise_shape) < 1:
        raise VariationRefused("variation noise: seed resize needs at least 8 pixels on each side")
    noise = draw(seed, noise_shape)
    if strength != 0:
        noise = slerp(xp, strength, noise, draw(subseed, noise_shape))
    if noise_shape == (channels, height, width):
        return noise
    return paste_centre(draw(seed, (channels, height, width)), noise)


class StableNewVariationKSampler:
    """``KSampler`` whose starting noise takes a variation seed, its strength and seed resize."""

    @classmethod
    def INPUT_TYPES(cls):
        import comfy.samplers

        seed = ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF})
        side = ("INT", {"default": 0, "min": 0, "max": 8192})
        return {
            "required": {
                "model": ("MODEL",),
                "seed": seed,
                "steps": ("INT", {"default": 20, "min": 1, "max": 10000}),
                "cfg": ("FLOAT", {"default": 7.0, "min": 0.0, "max": 100.0}),
                "sampler_name": (comfy.samplers.KSampler.SAMPLERS,),
                "scheduler": (comfy.samplers.KSampler.SCHEDULERS,),
                "positive": ("CONDITIONING",),
                "negative": ("CONDITIONING",),
                "latent_image": ("LATENT",),
                "denoise": ("FLOAT", {"default": 1.0, "min": 0.0, "max": 1.0}),
                "subseed": seed,
                "subseed_strength": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 1.0}),
                "seed_resize_from_h": side,
                "seed_resize_from_w": side,
            }
        }

    RETURN_TYPES = ("LATENT",)
    FUNCTION = "sample"
    CATEGORY = _CATEGORY

    def sample(
        self,
        model,
        seed,
        steps,
        cfg,
        sampler_name,
        scheduler,
        positive,
        negative,
        latent_image,
        denoise,
        subseed,
        subseed_strength,
        seed_resize_from_h,
        seed_resize_from_w,
    ):
        import comfy.sample
        import comfy.utils
        import torch

        latent = comfy.sample.fix_empty_latent_channels(
            model, latent_image["samples"], latent_image.get("downscale_ratio_spacial")
        )
        if len(latent.shape) != 4 or latent.shape[0] != 1:
            raise VariationRefused("variation noise: one picture latent at a time")

        def draw(draw_seed, shape):
            # ``torch.manual_seed`` as KSampler uses it: the same CPU stream for the same seed.
            return torch.randn(
                shape, dtype=torch.float32, device="cpu", generator=torch.manual_seed(draw_seed)
            )

        noise = initial_noise(
            torch,
            draw,
            tuple(latent.shape[1:]),
            seed,
            subseed,
            float(subseed_strength),
            seed_resize_from_h,
            seed_resize_from_w,
        ).unsqueeze(0)
        progress = comfy.utils.ProgressBar(steps)
        samples = comfy.sample.sample(
            model,
            noise.to(dtype=latent.dtype),
            steps,
            cfg,
            sampler_name,
            scheduler,
            positive,
            negative,
            latent,
            denoise=denoise,
            callback=lambda step, x0, x, total: progress.update_absolute(step + 1, total),
            disable_pbar=not comfy.utils.PROGRESS_BAR_ENABLED,
            seed=seed,
        )
        out = latent_image.copy()
        out.pop("downscale_ratio_spacial", None)
        out["samples"] = samples
        return (out,)


NODE_CLASS_MAPPINGS = {"StableNewVariationKSampler": StableNewVariationKSampler}
NODE_DISPLAY_NAME_MAPPINGS = {"StableNewVariationKSampler": "StableNew KSampler (variation seed)"}
