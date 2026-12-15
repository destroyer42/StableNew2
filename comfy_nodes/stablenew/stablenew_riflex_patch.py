"""VIDEO-06A: RIFLEx for Wan (StableNew's own ComfyUI node).

Written from the method's paper, not from any code: Zhao, Zhang, Wang et al., "RIFLEx: A Free Lunch for Length
Extrapolation in Video Diffusion Transformers" (arXiv 2502.15894).  The paper's rule: when a clip is longer than the
model was trained for, the one temporal rotary frequency whose period is about the clip's length (the "intrinsic
frequency", index ``k``) makes the motion repeat.  Lower that single frequency to ``0.9 * 2 * pi / L`` (``L`` = the
clip's length in latent frames) and leave every other frequency alone.  Only the temporal axis of Wan's rotary
embedding is touched.

``k`` is 1-based, and 0 means off: the model is returned unchanged.  Which ``k`` suits Wan 2.2 A14B has not been
measured here; VIDEO-06B chooses it.  Nothing is read from ComfyUI at import except ``torch`` and ``comfy``; the
arithmetic (:func:`temporal_omega`, :func:`latent_frames`) is plain Python.
"""

from __future__ import annotations

_CATEGORY = "stablenew/experimental"
_TEMPORAL_COMPRESSION = 4
_TWO_PI = 6.283185307179586


class RiflexRefused(ValueError):
    """The request does not fit the model; the message says why."""


def latent_frames(length: int) -> int:
    """Latent frames of a ``4n + 1`` pixel-frame clip."""

    if length < 1 or (length - 1) % _TEMPORAL_COMPRESSION:
        raise RiflexRefused(f"riflex: the clip length must be 4n+1 frames; got {length}")
    return (length - 1) // _TEMPORAL_COMPRESSION + 1


def temporal_omega(dim: int, theta: float, k: int, latent_length: int) -> list[float]:
    """Wan's temporal rotary frequencies for an axis of ``dim`` channels, with the ``k``-th one (1-based) lowered.

    ``k`` 0 returns the stock frequencies.
    """

    if dim < 2 or dim % 2:
        raise RiflexRefused(
            f"riflex: the temporal axis has {dim} channels; expected an even number"
        )
    count = dim // 2
    if not 0 <= k <= count:
        raise RiflexRefused(f"riflex: k must be between 0 and {count}; got {k}")
    if latent_length < 1:
        raise RiflexRefused("riflex: the clip has no frames")
    omega = [1.0 / (theta ** (i * (dim - 2) / dim / max(count - 1, 1))) for i in range(count)]
    if k:
        omega[k - 1] = 0.9 * _TWO_PI / latent_length
    return omega


def _build_embedder(original, k: int, latent_length: int):
    """An ``EmbedND`` stand-in whose temporal axis uses the lowered frequency."""

    import torch

    class RiflexEmbedND(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.dim = original.dim
            self.theta = original.theta
            self.axes_dim = original.axes_dim
            self.omega = temporal_omega(self.axes_dim[0], self.theta, k, latent_length)

        def forward(self, ids):
            from comfy.ldm.flux.math import rope

            parts = []
            for axis in range(ids.shape[-1]):
                if axis:
                    parts.append(rope(ids[..., axis], self.axes_dim[axis], self.theta))
                    continue
                omega = torch.tensor(self.omega, dtype=torch.float64)
                angle = torch.einsum(
                    "...n,d->...nd", ids[..., 0].to(dtype=torch.float32, device="cpu"), omega
                )
                rot = torch.stack([angle.cos(), -angle.sin(), angle.sin(), angle.cos()], dim=-1)
                parts.append(
                    rot.reshape(*rot.shape[:-1], 2, 2).to(dtype=torch.float32, device=ids.device)
                )
            return torch.cat(parts, dim=-3).unsqueeze(1)

    return RiflexEmbedND()


class StableNewRiflexPatch:
    """``MODEL`` to a ``MODEL`` with RIFLEx's lowered temporal frequency (``k`` 0 = unchanged)."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "k": ("INT", {"default": 0, "min": 0, "max": 64}),
                "length": ("INT", {"default": 81, "min": 1, "max": 4097, "step": 4}),
            }
        }

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "apply"
    CATEGORY = _CATEGORY

    def apply(self, model, k, length):
        if not k:
            return (model,)
        frames = latent_frames(int(length))
        import comfy.utils

        original = comfy.utils.get_attr(model.model, "diffusion_model.rope_embedder")
        patched = model.clone()
        patched.add_object_patch(
            "diffusion_model.rope_embedder", _build_embedder(original, int(k), frames)
        )
        return (patched,)


NODE_CLASS_MAPPINGS = {"StableNewRiflexPatch": StableNewRiflexPatch}
NODE_DISPLAY_NAME_MAPPINGS = {"StableNewRiflexPatch": "StableNew RIFLEx patch"}
