"""TURBO-NEGATIVE: a negative prompt for Qwen-Image 2.1 Turbo and Z-Image Turbo at CFG 1 (StableNew's own ComfyUI node).

Written from the published method (Normalized Attention Guidance, arXiv 2505.21179), not a copy of anyone's code;
licensed under the Apache License, Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0), distributed "AS IS"
without warranties or conditions of any kind.

The method: draw the positive and the negative half in one batch, and in every attention layer push the picture tokens
of the positive away from those of the negative, limit how much larger they may get, and blend the result back in.
``strength`` is the push itself, so ComfyUI's own ``nag_scale`` of 5 is a strength of 4 here.

Why not ComfyUI's own node: it hangs on a patch point these two models do not have.  This one hangs on the attention
call, which every model has, and works out from the token counts which part of a call is the picture.

Both halves must sit in one batch, and ComfyUI batches them only when their text is equally long.  So the node takes the
two conditionings as well and pads the shorter one; no picture token sees the padding.  A half drawn on its own is an
error with the reason, never a picture without the negative.
"""

from __future__ import annotations

_CATEGORY = "stablenew/guidance"
_KEY = "stablenew_attention_guidance"
_POSITIVE, _NEGATIVE = 0, 1
#: The model classes this node knows, and the attribute that holds the layers whose picture tokens are guided.
_LAYERS = {"QwenImage21Transformer2DModel": "transformer_blocks", "NextDiT": "layers"}
#: Conditioning entries that add tokens, limit the area or the steps, or keep the halves out of one batch.
_NOT_SUPPORTED = (
    "reference_latents",
    "control",
    "area",
    "mask",
    "hooks",
    "start_percent",
    "end_percent",
    "unclip_conditioning",
    "gligen",
)


class GuidanceRefused(ValueError):
    """The negative cannot be applied; the message says why."""


class Layout:
    """Where text and picture sit in the attention calls of one model evaluation."""

    def __init__(self, text: int, picture: int, picture_padded: int, text_calls: bool):
        self.text = text
        self.picture = picture
        self.picture_padded = picture_padded
        #: Whether text attends to all text (then padding must be hidden there too).
        self.text_calls = text_calls

    def kind(self, queries: int, keys: int) -> str:
        """``picture`` (guide it), ``text`` (hide padding only) or ``other`` (leave it alone)."""

        if keys == self.text + self.picture_padded and queries in (keys, self.picture_padded):
            return "picture"
        if self.text_calls and queries == keys == self.text:
            return "text"
        return "other"


class State:
    """One guided model: its settings, and what happened in the last sampling run."""

    def __init__(self, strength, alpha, tau, layers, lengths):
        self.strength, self.alpha, self.tau = strength, alpha, tau
        self.layers = layers
        self.lengths = lengths  # text rows before padding: (positive, negative)
        self.layout: Layout | None = None
        self.halves: list[int] = []
        self.reset()

    def reset(self) -> None:
        self.evaluations = 0
        self.applied = 0
        self.in_evaluation = 0

    def report(self) -> dict:
        positive, negative = self.lengths
        return {
            "evaluations": self.evaluations,
            "applied": self.applied,
            "layers": self.layers,
            "positive_tokens": positive,
            "negative_tokens": negative,
            "positive_padded": max(0, negative - positive),
        }


def guide(xp, positive, negative, strength: float, alpha: float, tau: float):
    """The guided picture tokens ``(..., channels)``; ``xp`` is ``torch`` or ``numpy``."""

    pushed = positive + strength * (positive - negative)
    before = xp.clip(abs(positive).sum(-1)[..., None], 1e-6, None)
    ratio = xp.clip(abs(pushed).sum(-1)[..., None], 1e-6, None) / before
    limited = pushed * xp.where(ratio > tau, tau / ratio, xp.ones_like(ratio))
    return alpha * limited + (1.0 - alpha) * positive


def qwen_layout(latent_shape, text: int) -> Layout:
    if len(latent_shape) != 4:
        raise GuidanceRefused("attention guidance: only single pictures are supported")
    picture = latent_shape[2] * latent_shape[3]
    return Layout(
        text, picture, picture, text_calls=False
    )  # text is causal: it never sees rows after it


def zimage_layout(latent_shape, text: int, multiple: int) -> Layout:
    if len(latent_shape) != 4:
        raise GuidanceRefused("attention guidance: only single pictures are supported")
    picture = -(-latent_shape[2] // 2) * -(-latent_shape[3] // 2)
    text_padded = -(-text // multiple) * multiple
    picture_padded = -(-picture // multiple) * multiple
    if text_padded == picture_padded:
        raise GuidanceRefused(
            "attention guidance: the text is as long as the picture; change either"
        )
    return Layout(text_padded, picture, picture_padded, text_calls=True)


def _pad(torch, conditioning, length: int):
    tensor, extra = conditioning[0]
    missing = length - tensor.shape[1]
    if missing:
        rows = torch.zeros(
            (tensor.shape[0], missing, tensor.shape[2]), dtype=tensor.dtype, device=tensor.device
        )
        tensor = torch.cat([tensor, rows], dim=1)
    # The mask would mark the padding, but the halves only batch when they carry the same one; keys are hidden below.
    return [[tensor, {k: v for k, v in extra.items() if k != "attention_mask"}]]


def _check_conditioning(name: str, conditioning) -> None:
    if len(conditioning) != 1:
        raise GuidanceRefused(f"attention guidance: the {name} must be one plain prompt")
    found = [key for key in _NOT_SUPPORTED if conditioning[0][1].get(key) is not None]
    if found:
        raise GuidanceRefused(
            f"attention guidance: the {name} carries {found[0]}, which is not supported"
        )


def _hide_padding(torch, state: State, mask, rows: int, keys: int, like):
    """``mask`` with the padded text rows of the shorter half hidden from every query; unchanged without padding."""

    longest = max(state.lengths)
    if min(state.lengths) == longest:
        return mask
    seen = torch.ones((rows, 1, 1, keys), dtype=torch.bool, device=like.device)
    size = rows // len(state.halves)
    for index, half in enumerate(state.halves):
        seen[index * size : (index + 1) * size, :, :, state.lengths[half] : longest] = False
    if mask is None:
        return seen
    if mask.ndim == 2:
        mask = mask[None, None]
    elif mask.ndim == 3:
        mask = mask[:, None]
    if mask.dtype == torch.bool:
        return mask & seen
    return mask.masked_fill(~seen, -torch.finfo(mask.dtype).max)


def _attention_override(torch, state: State, previous):
    def override(func, q, k, v, heads, mask=None, *args, **kwargs):
        def attend(new_mask):
            if previous is not None:
                return previous(func, q, k, v, heads, new_mask, *args, **kwargs)
            return func(q, k, v, heads, new_mask, *args, **kwargs)

        layout = state.layout
        # (batch, tokens, channels) or, already split into heads, (batch, heads, tokens, channels)
        kind = "other" if layout is None else layout.kind(q.shape[-2], k.shape[-2])
        if kind == "other":
            return attend(mask)
        out = attend(_hide_padding(torch, state, mask, q.shape[0], k.shape[-2], q))
        if kind == "text":
            return out
        start = q.shape[-2] - layout.picture_padded
        tokens = slice(start, start + layout.picture)
        size = out.shape[0] // len(state.halves)
        at_positive = state.halves.index(_POSITIVE) * size
        at_negative = state.halves.index(_NEGATIVE) * size
        guided = guide(
            torch,
            out[at_positive : at_positive + size, tokens].float(),
            out[at_negative : at_negative + size, tokens].float(),
            state.strength,
            state.alpha,
            state.tau,
        ).to(out.dtype)
        out = out.clone()
        out[at_positive : at_positive + size, tokens] = guided
        out[at_negative : at_negative + size, tokens] = guided
        state.in_evaluation += 1
        return out

    return override


def _evaluation_wrapper(state: State):
    def wrapper(executor, x, timestep, context, *args, **kwargs):
        model = executor.class_obj
        options = kwargs.get("transformer_options")
        if options is None:
            options = next((a for a in args if isinstance(a, dict) and "cond_or_uncond" in a), {})
        halves = list(options.get("cond_or_uncond", []))
        if sorted(halves) != [_POSITIVE, _NEGATIVE]:
            raise GuidanceRefused(
                "attention guidance: the prompt and the negative were not drawn together "
                f"(this batch holds {halves}); there is too little free GPU memory or they differ in length"
            )
        if context.shape[1] != max(state.lengths):
            raise GuidanceRefused(
                f"attention guidance: {context.shape[1]} text rows, expected {max(state.lengths)}; "
                "connect both conditionings this node returns"
            )
        if type(model).__name__ == "NextDiT":
            layout = zimage_layout(x.shape, context.shape[1], model.pad_tokens_multiple)
        else:
            layout = qwen_layout(x.shape, context.shape[1])
        state.layout, state.halves, state.in_evaluation = layout, halves, 0
        try:
            result = executor(x, timestep, context, *args, **kwargs)
        finally:
            state.layout = None
        if state.in_evaluation != state.layers:
            raise GuidanceRefused(
                f"attention guidance: applied in {state.in_evaluation} of {state.layers} layers"
            )
        state.evaluations += 1
        state.applied += state.in_evaluation
        return result

    return wrapper


def _run_wrapper(state: State):
    def wrapper(executor, *args, **kwargs):
        state.reset()
        result = executor(*args, **kwargs)
        if not state.applied:
            raise GuidanceRefused("attention guidance: the negative was never applied")
        return result

    return wrapper


class StableNewAttentionGuidance:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "positive": ("CONDITIONING",),
                "negative": ("CONDITIONING",),
                "strength": ("FLOAT", {"default": 4.0, "min": 0.0, "max": 20.0, "step": 0.1}),
                "alpha": ("FLOAT", {"default": 0.5, "min": 0.0, "max": 1.0, "step": 0.01}),
                "tau": ("FLOAT", {"default": 1.5, "min": 1.0, "max": 10.0, "step": 0.01}),
            }
        }

    RETURN_TYPES = ("MODEL", "CONDITIONING", "CONDITIONING")
    RETURN_NAMES = ("model", "positive", "negative")
    FUNCTION = "apply"
    CATEGORY = _CATEGORY

    def apply(self, model, positive, negative, strength, alpha, tau):
        if strength == 0 or alpha == 0:
            return (model, positive, negative)
        import torch
        from comfy.patcher_extension import WrappersMP

        network = model.get_model_object("diffusion_model")
        name = type(network).__name__
        if name not in _LAYERS:
            raise GuidanceRefused(f"attention guidance: {name} is not supported")
        if name == "NextDiT" and not network.pad_tokens_multiple:
            raise GuidanceRefused(
                "attention guidance: of the Lumina models only Z-Image is supported"
            )
        _check_conditioning("prompt", positive)
        _check_conditioning("negative", negative)
        lengths = (positive[0][0].shape[1], negative[0][0].shape[1])
        state = State(strength, alpha, tau, len(getattr(network, _LAYERS[name])), lengths)

        guided = model.clone()
        options = guided.model_options.setdefault("transformer_options", {})
        if _KEY in options:
            raise GuidanceRefused("attention guidance: this model is already guided")
        options[_KEY] = state
        options["optimized_attention_override"] = _attention_override(
            torch, state, options.get("optimized_attention_override")
        )
        guided.disable_model_cfg1_optimization()  # at CFG 1 ComfyUI would not draw the negative at all
        guided.add_wrapper_with_key(WrappersMP.DIFFUSION_MODEL, _KEY, _evaluation_wrapper(state))
        guided.add_wrapper_with_key(WrappersMP.OUTER_SAMPLE, _KEY, _run_wrapper(state))
        return (guided, _pad(torch, positive, max(lengths)), _pad(torch, negative, max(lengths)))


class StableNewAttentionGuidanceReport:
    """Passes the latent on and puts what the guidance did into the prompt's history."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"latent": ("LATENT",), "model": ("MODEL",)}}

    RETURN_TYPES = ("LATENT",)
    FUNCTION = "report"
    CATEGORY = _CATEGORY

    def report(self, latent, model):
        state = model.model_options.get("transformer_options", {}).get(_KEY)
        return {
            "ui": {"guidance": [state.report() if state else {"applied": 0}]},
            "result": (latent,),
        }


NODE_CLASS_MAPPINGS = {
    "StableNewAttentionGuidance": StableNewAttentionGuidance,
    "StableNewAttentionGuidanceReport": StableNewAttentionGuidanceReport,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "StableNewAttentionGuidance": "Negative at CFG 1, Qwen 2.1 / Z-Image Turbo (StableNew)",
    "StableNewAttentionGuidanceReport": "Negative at CFG 1: what was applied (StableNew)",
}
