"""TURBO-NEGATIVE: our attention guidance node on CPU, with small stand-ins for the two models."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from tests.helpers.owned_comfy_node import OWNED_NODES, load_owned_node

FILE = OWNED_NODES / "stablenew_attention_guidance.py"
WRAPPERS = SimpleNamespace(DIFFUSION_MODEL="diffusion_model", OUTER_SAMPLE="outer_sample")
WIDTH = 6


@pytest.fixture()
def node(monkeypatch):
    return load_owned_node(FILE, monkeypatch, {"comfy.patcher_extension": {"WrappersMP": WRAPPERS}})


# -- the arithmetic and the layout (no torch needed) -----------------------------------------------------------------


def test_the_push_is_limited_and_blended(node) -> None:
    positive, negative = np.array([[2.0, 2.0]]), np.array([[1.0, 2.0]])
    # pushed = [2 + 4, 2] = [6, 2], twice as large as [2, 2]: limited to 1.5 times, [4.5, 1.5]; half of each.
    np.testing.assert_allclose(node.guide(np, positive, negative, 4.0, 0.5, 1.5), [[3.25, 1.75]])
    # Below the limit nothing is scaled.
    np.testing.assert_allclose(node.guide(np, positive, negative, 1.0, 1.0, 1.5), [[3.0, 2.0]])
    np.testing.assert_allclose(node.guide(np, positive, positive, 4.0, 0.5, 1.5), positive)
    np.testing.assert_allclose(node.guide(np, positive, negative, 0.0, 0.5, 1.5), positive)
    assert not np.isnan(node.guide(np, positive * 0, positive * 0, 4.0, 0.5, 1.5)).any()


def test_the_qwen_layout_guides_the_picture_call_and_leaves_the_text_call(node) -> None:
    layout = node.qwen_layout((2, 64, 4, 5), 7)
    assert layout.kind(20, 27) == "picture"
    assert layout.kind(7, 7) == layout.kind(20, 20) == "other"


def test_the_zimage_layout_counts_the_padding_to_32(node) -> None:
    layout = node.zimage_layout((2, 16, 26, 20), 33, 32)  # 13 x 10 = 130, padded to 160; text to 64
    assert (layout.picture, layout.picture_padded, layout.text) == (130, 160, 64)
    assert layout.kind(224, 224) == "picture"
    assert layout.kind(64, 64) == "text"
    assert layout.kind(160, 160) == "other"
    with pytest.raises(node.GuidanceRefused, match="as long as the picture"):
        node.zimage_layout((2, 16, 16, 16), 33, 32)
    with pytest.raises(node.GuidanceRefused, match="single pictures"):
        node.zimage_layout((2, 16, 1, 26, 20), 33, 32)


# -- the node on stand-ins -------------------------------------------------------------------------------------------


class _Executor:
    def __init__(self, function, class_obj=None):
        self._function, self.class_obj = function, class_obj

    def __call__(self, *args, **kwargs):
        return self._function(*args, **kwargs)


def _attention(q, k, v, heads, mask=None, **_kwargs):
    """Every query gets the mean of the values it may see, plus itself: enough to follow what each token saw."""

    import torch

    if q.ndim == 4:
        q, k, v = (t.transpose(1, 2).flatten(2) for t in (q, k, v))
    seen = torch.ones((q.shape[0], q.shape[1], k.shape[1]), dtype=torch.bool)
    if mask is not None:
        seen = seen & mask.reshape(-1, mask.shape[-2], mask.shape[-1])
    weights = seen.to(v.dtype)
    return q + weights @ v / weights.sum(-1, keepdim=True)


class QwenImage21Transformer2DModel:
    """Text first in a call of its own, then the picture looking at both; the arguments come by position."""

    def __init__(self, layers=2):
        self.transformer_blocks = [None] * layers
        self.text_seen = None

    def forward(self, x, timestep, context, refs=None, slots=None, transformer_options=None):
        import torch

        def attend(*args, **kwargs):
            override = transformer_options.get("optimized_attention_override")
            if override is None:
                return _attention(*args, **kwargs)
            return override(_attention, *args, transformer_options=transformer_options, **kwargs)

        text, picture = context, x.flatten(2).transpose(1, 2)
        causal = torch.ones((text.shape[1],) * 2, dtype=torch.bool).tril()[None, None]
        for _ in self.transformer_blocks:
            keys = torch.cat([text, picture], dim=1)
            picture = attend(picture, keys, keys, 1)
            text = attend(text, text, text, 1, mask=causal)
        self.text_seen = text
        return picture.transpose(1, 2).reshape(x.shape)


class NextDiT:
    """Text and picture padded to 4 here, refined apart, then together, with the heads split off."""

    pad_tokens_multiple = 4

    def __init__(self, layers=2):
        self.layers = [None] * layers

    def forward(self, x, timesteps, context, num_tokens=0, transformer_options=None):
        import torch

        def attend(tokens):
            split = tokens.unflatten(2, (2, -1)).transpose(1, 2)
            override = transformer_options.get("optimized_attention_override")
            args = (split, split, split, 2, None)
            if override is None:
                return _attention(*args)
            return override(_attention, *args, skip_reshape=True)

        def padded(tokens):
            missing = -tokens.shape[1] % 4
            return torch.cat([tokens, tokens.new_full((tokens.shape[0], missing, WIDTH), 0.5)], 1)

        batch, channels, height, width = x.shape
        picture = x.unfold(2, 2, 2).unfold(3, 2, 2).mean((-1, -2)).flatten(2).transpose(1, 2)
        count = picture.shape[1]
        text, picture = attend(padded(context)), attend(padded(picture))
        both = torch.cat([text, picture], dim=1)
        for _ in self.layers:
            both = attend(both)
        self.after = both
        out = both[:, text.shape[1] : text.shape[1] + count].transpose(1, 2)
        out = out.reshape(batch, channels, height // 2, width // 2)
        return out.repeat_interleave(2, 2).repeat_interleave(2, 3)


class _Patcher:
    def __init__(self, network, options=None):
        self.network, self.wrappers = network, {}
        self.model_options = options or {"transformer_options": {}}
        self.cfg1_off = False

    def clone(self):
        options = {"transformer_options": dict(self.model_options["transformer_options"])}
        return _Patcher(self.network, options)

    def get_model_object(self, name):
        assert name == "diffusion_model"
        return self.network

    def disable_model_cfg1_optimization(self):
        self.cfg1_off = True

    def add_wrapper_with_key(self, kind, key, wrapper):
        self.wrappers[kind] = wrapper

    def sample(self, x, positive, negative, halves=(1, 0), steps=1):
        """What ComfyUI does at CFG 1 with a kept negative: one batch of both halves; the positive one is the result."""

        import torch

        rows = {0: positive[0][0], 1: negative[0][0]}
        context = torch.cat([rows[half] for half in halves])
        options = {**self.model_options["transformer_options"], "cond_or_uncond": list(halves)}
        call = self.network.forward
        if "diffusion_model" in self.wrappers:
            inner = _Executor(self.network.forward, self.network)

            def call(*args, **kwargs):
                return self.wrappers["diffusion_model"](inner, *args, **kwargs)

        def run():
            for _ in range(steps):
                batch = torch.cat([x] * len(halves))
                if isinstance(self.network, NextDiT):
                    out = call(batch, None, context, num_tokens=1, transformer_options=options)
                else:
                    out = call(batch, None, context, None, None, options)
            return out[list(halves).index(0)]

        if "outer_sample" in self.wrappers:
            return self.wrappers["outer_sample"](_Executor(run))
        return run()


def _case(network, text=5, other=3):
    torch = pytest.importorskip("torch")  # CI has no torch
    draw = torch.Generator().manual_seed(4)
    x = torch.randn((1, WIDTH, 8, 6), generator=draw)
    positive = [[torch.randn((1, text, WIDTH), generator=draw), {"attention_mask": 1, "k": 2}]]
    negative = [[torch.randn((1, other, WIDTH), generator=draw), {}]]
    return torch, _Patcher(network), x, positive, negative


NETWORKS = [QwenImage21Transformer2DModel, NextDiT]


@pytest.mark.parametrize("network", NETWORKS)
def test_the_negative_changes_the_picture_and_is_counted(node, network) -> None:
    torch, model, x, positive, negative = _case(network())
    plain = model.sample(x, positive, negative, halves=(0,))
    guided, pos, neg = node.StableNewAttentionGuidance().apply(
        model, positive, negative, 4.0, 0.5, 1.5
    )
    assert guided.cfg1_off and not model.cfg1_off and not model.model_options["transformer_options"]
    assert pos[0][0].shape == neg[0][0].shape == (1, 5, WIDTH)
    assert pos[0][1] == {"k": 2} and positive[0][1]["attention_mask"] == 1
    drawn = guided.sample(x, pos, neg, steps=3)
    assert not torch.allclose(drawn, plain)
    result = node.StableNewAttentionGuidanceReport().report("latent", guided)
    assert result["result"] == ("latent",)
    assert result["ui"]["guidance"] == [
        {
            "evaluations": 3,
            "applied": 6,
            "layers": 2,
            "positive_tokens": 5,
            "negative_tokens": 3,
            "positive_padded": 0,
        }
    ]
    # Which half comes first in the batch does not matter, and a second run counts afresh.
    assert torch.allclose(guided.sample(x, pos, neg, halves=(0, 1), steps=3), drawn)
    assert (
        node.StableNewAttentionGuidanceReport().report("l", guided)["ui"]["guidance"][0]["applied"]
        == 6
    )


@pytest.mark.parametrize("network", NETWORKS)
def test_the_same_text_on_both_sides_or_strength_zero_changes_nothing(node, network) -> None:
    torch, model, x, positive, negative = _case(network())
    plain = model.sample(x, positive, negative, halves=(0,))
    apply = node.StableNewAttentionGuidance().apply
    assert apply(model, positive, negative, 0.0, 0.5, 1.5) == (model, positive, negative)
    assert apply(model, positive, negative, 4.0, 0.0, 1.5) == (model, positive, negative)
    guided, pos, neg = apply(model, positive, positive, 4.0, 0.5, 1.5)
    assert torch.allclose(guided.sample(x, pos, neg), plain, atol=1e-5)


def test_only_picture_tokens_change(node) -> None:
    torch, model, x, positive, negative = _case(network := NextDiT(layers=1))
    guided, pos, neg = node.StableNewAttentionGuidance().apply(
        model, positive, negative, 4.0, 0.5, 1.5
    )
    model.sample(x, pos, pos)
    before = network.after[1]
    guided.sample(x, pos, neg)
    after = network.after[1]
    # 5 text rows padded to 8, then 12 picture tokens.
    assert torch.allclose(after[:8], before[:8], atol=1e-5)
    assert (after[8:] - before[8:]).abs().sum(-1).min() > 1e-4


def test_the_padding_of_the_shorter_text_is_never_seen(node) -> None:
    for network in NETWORKS:
        torch, model, x, positive, negative = _case(network())
        guided, pos, neg = node.StableNewAttentionGuidance().apply(
            model, positive, negative, 4.0, 0.5, 1.5
        )
        drawn = guided.sample(x, pos, neg)
        neg[0][0][:, 3:] = 1000.0
        assert torch.allclose(guided.sample(x, pos, neg), drawn, atol=1e-5)


def test_a_longer_negative_pads_the_prompt_and_says_so(node) -> None:
    _, model, x, positive, negative = _case(NextDiT(), text=3, other=6)
    guided, pos, neg = node.StableNewAttentionGuidance().apply(
        model, positive, negative, 4.0, 0.5, 1.5
    )
    guided.sample(x, pos, neg)
    report = node.StableNewAttentionGuidanceReport().report("l", guided)["ui"]["guidance"][0]
    assert report["positive_padded"] == 3


def test_split_or_unequal_halves_are_an_error_not_a_silent_skip(node) -> None:
    _, model, x, positive, negative = _case(QwenImage21Transformer2DModel())
    guided, pos, neg = node.StableNewAttentionGuidance().apply(
        model, positive, negative, 4.0, 0.5, 1.5
    )
    for halves in ((0,), (1,)):
        with pytest.raises(node.GuidanceRefused, match="not drawn together"):
            guided.sample(x, pos, neg, halves=halves)
    with pytest.raises(node.GuidanceRefused, match="connect both conditionings"):
        guided.sample(x, [[pos[0][0][:, :4], {}]], [[neg[0][0][:, :4], {}]])
    with pytest.raises(node.GuidanceRefused, match="never applied"):
        guided.wrappers["outer_sample"](_Executor(lambda: None))


def test_a_model_whose_attention_does_not_reach_the_node_is_an_error(node) -> None:
    network = QwenImage21Transformer2DModel()
    _, model, x, positive, negative = _case(network)
    guided, pos, neg = node.StableNewAttentionGuidance().apply(
        model, positive, negative, 4.0, 0.5, 1.5
    )
    network.transformer_blocks.append(None)  # one layer more than the node was told
    with pytest.raises(node.GuidanceRefused, match="3 of 2 layers"):
        guided.sample(x, pos, neg)


def test_an_earlier_attention_override_is_still_called(node) -> None:
    _, model, x, positive, negative = _case(NextDiT())
    calls = []

    def earlier(func, *args, **kwargs):
        calls.append(1)
        return func(*args, **kwargs)

    model.model_options["transformer_options"]["optimized_attention_override"] = earlier
    guided, pos, neg = node.StableNewAttentionGuidance().apply(
        model, positive, negative, 4.0, 0.5, 1.5
    )
    guided.sample(x, pos, neg)
    assert len(calls) == 4  # both refiners and both layers


def test_what_the_node_cannot_do_is_refused(node) -> None:
    _, model, _, positive, negative = _case(NextDiT())
    apply = node.StableNewAttentionGuidance().apply
    with pytest.raises(node.GuidanceRefused, match="object is not supported"):
        apply(_Patcher(object()), positive, negative, 4.0, 0.5, 1.5)
    with pytest.raises(node.GuidanceRefused, match="one plain prompt"):
        apply(model, positive * 2, negative, 4.0, 0.5, 1.5)
    with pytest.raises(node.GuidanceRefused, match="negative carries control"):
        apply(model, positive, [[negative[0][0], {"control": object()}]], 4.0, 0.5, 1.5)
    guided, pos, neg = apply(model, positive, negative, 4.0, 0.5, 1.5)
    with pytest.raises(node.GuidanceRefused, match="already guided"):
        apply(guided, pos, neg, 4.0, 0.5, 1.5)
    lumina = NextDiT()
    lumina.pad_tokens_multiple = None
    with pytest.raises(node.GuidanceRefused, match="only Z-Image"):
        apply(_Patcher(lumina), positive, negative, 4.0, 0.5, 1.5)
