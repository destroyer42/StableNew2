"""VARIATION-SEED-REST: a variation seed for the newer picture models (StableNew's own ComfyUI node).

Written from the method as Forge Neo behaves it, not a copy of its code; licensed under the Apache License, Version 2.0
(http://www.apache.org/licenses/LICENSE-2.0), distributed "AS IS" without warranties or conditions of any kind.

``RandomNoise`` with one difference: a second seed's noise is mixed into the first's by spherical interpolation, each
latent channel on its own, which is the rule Forge Neo uses for every model.  Both noises are drawn on the CPU as
``RandomNoise`` draws one, so strength 0 is exactly its noise and strength 1 exactly the second seed's.
"""

from __future__ import annotations

_CATEGORY = "stablenew/sampling"
_EPS = 1e-6


class SeedVariationRefused(ValueError):
    """The request cannot be drawn; the message says why."""


def mix(xp, strength: float, low, high):
    """Interpolate two noises of shape ``(channels, ...)`` per channel; ``xp`` is ``torch`` or ``numpy``."""

    channels = low.shape[0]
    first, second = low.reshape(channels, -1), high.reshape(channels, -1)
    first_unit = first / (((first * first).sum(1)) ** 0.5 + _EPS)[:, None]
    second_unit = second / (((second * second).sum(1)) ** 0.5 + _EPS)[:, None]
    dot = (first_unit * second_unit).sum(1).clip(-1 + _EPS, 1 - _EPS)
    omega = xp.arccos(dot)
    turn = xp.sin(omega)
    out = (xp.sin((1.0 - strength) * omega) / turn)[:, None] * first
    out = out + (xp.sin(strength * omega) / turn)[:, None] * second
    return out.reshape(low.shape)


class VariedNoise:
    """A NOISE input: ``seed`` is the first seed (ancestral samplers go on from it), as ``RandomNoise`` gives it."""

    def __init__(self, seed: int, subseed: int, strength: float) -> None:
        self.seed = seed
        self.subseed = subseed
        self.strength = strength

    def generate_noise(self, input_latent):
        import torch

        latent = input_latent["samples"]
        if getattr(latent, "is_nested", False) or latent.shape[0] != 1:
            raise SeedVariationRefused("variation noise: one picture latent at a time")

        def draw(seed):
            # ``torch.manual_seed`` as RandomNoise uses it: the same CPU stream for the same seed.
            return torch.randn(
                tuple(latent.shape),
                dtype=torch.float32,
                device="cpu",
                generator=torch.manual_seed(seed),
            )

        if self.strength <= 0:
            noise = draw(self.seed)
        elif self.strength >= 1:
            noise = draw(self.subseed)
        else:
            noise = mix(torch, self.strength, draw(self.seed)[0], draw(self.subseed)[0])[None]
        return noise.to(dtype=latent.dtype)


class StableNewVariationNoise:
    """``RandomNoise`` that takes a variation seed and its strength."""

    @classmethod
    def INPUT_TYPES(cls):
        seed = ("INT", {"default": 0, "min": 0, "max": 0xFFFFFFFFFFFFFFFF})
        return {
            "required": {
                "noise_seed": seed,
                "subseed": seed,
                "subseed_strength": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 1.0}),
            }
        }

    RETURN_TYPES = ("NOISE",)
    FUNCTION = "get_noise"
    CATEGORY = _CATEGORY

    def get_noise(self, noise_seed, subseed, subseed_strength):
        return (VariedNoise(noise_seed, subseed, float(subseed_strength)),)


NODE_CLASS_MAPPINGS = {"StableNewVariationNoise": StableNewVariationNoise}
NODE_DISPLAY_NAME_MAPPINGS = {"StableNewVariationNoise": "StableNew noise (variation seed)"}
