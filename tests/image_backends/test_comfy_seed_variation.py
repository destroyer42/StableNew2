"""VARIATION-SEED-REST: the variation seed of Klein, Z-Image and Qwen-Image on ComfyUI (CPU only, no ComfyUI).

The reference below is written element by element from Forge's documented method, separately from the node.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from src.image_backends.comfy_image_backend import ComfyImageUnavailable
from src.image_backends.comfy_qwen_image_profile import QWEN_IMAGE_21_TURBO_PROFILE_V1 as TURBO
from src.image_backends.comfy_seed_variation import (
    VARIATION_NOISE_FILE,
    VARIATION_NOISE_NODE,
    SeedVariationError,
    with_seed_variation,
)
from src.image_backends.seed_variation_settings import variation_problems
from src.video.owned_comfy_nodes import load_owned_nodes
from tests.helpers.comfy_image_fakes import FakeComfyClient, Pipeline, object_info, system_stats
from tests.helpers.owned_comfy_node import OWNED_NODES, load_owned_node
from tests.image_backends import test_comfy_image_backend_comfy100 as qwen
from tests.image_backends import test_comfy_klein_profile as klein
from tests.image_backends import test_comfy_zimage_profile as zimage

pytestmark = pytest.mark.usefixtures("isolated_cwd")
VARIATION = {"subseed": 99, "subseed_strength": 0.25}


# -- the node -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def node(monkeypatch):
    return load_owned_node(OWNED_NODES / VARIATION_NOISE_FILE, monkeypatch)


def _reference(strength: float, low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """Each channel is one long vector, turned towards the second seed's on the sphere."""

    out = np.empty_like(low)
    for c in range(low.shape[0]):
        a, b = low[c].ravel(), high[c].ravel()
        omega = math.acos(float(np.dot(a / np.linalg.norm(a), b / np.linalg.norm(b))))
        mixed = math.sin((1 - strength) * omega) * a + math.sin(strength * omega) * b
        out[c] = (mixed / math.sin(omega)).reshape(low[c].shape)
    return out


@pytest.mark.parametrize("shape", [(16, 8, 6), (16, 1, 8, 6)])  # Klein and Z-Image; Qwen-Image
@pytest.mark.parametrize("strength", [0.05, 0.5, 0.95])
def test_the_mix_is_forges_spherical_rule_per_channel(node, shape, strength: float) -> None:
    low = np.random.RandomState(1).standard_normal(shape)
    high = np.random.RandomState(2).standard_normal(shape)
    got = node.mix(np, strength, low, high)
    np.testing.assert_allclose(got, _reference(strength, low, high), rtol=1e-4, atol=1e-5)


def test_two_equal_noises_stay_finite(node) -> None:
    low = np.random.RandomState(1).standard_normal((4, 8, 8))
    np.testing.assert_allclose(node.mix(np, 0.4, low, low), low, rtol=1e-3, atol=1e-4)


def test_strength_zero_and_one_are_the_two_seeds_own_noise_and_a_repeat_is_the_same(node) -> None:
    torch = pytest.importorskip("torch")
    latent = {"samples": torch.zeros((1, 16, 8, 8))}

    def plain(seed: int):  # as ComfyUI's RandomNoise draws it
        return torch.randn((1, 16, 8, 8), generator=torch.manual_seed(seed), device="cpu")

    def drawn(strength: float):
        (noise,) = node.StableNewVariationNoise().get_noise(11, 22, strength)
        assert noise.seed == 11
        return noise.generate_noise(latent)

    assert torch.equal(drawn(0.0), plain(11)) and torch.equal(drawn(1.0), plain(22))
    assert torch.equal(drawn(0.3), drawn(0.3))
    assert not torch.equal(drawn(0.3), plain(11))
    with pytest.raises(node.SeedVariationRefused):
        node.VariedNoise(1, 2, 0.5).generate_noise({"samples": torch.zeros((2, 16, 8, 8))})


# -- the job ------------------------------------------------------------------------------------------------------------


def _with_node(info: dict[str, Any]) -> dict[str, Any]:
    info[VARIATION_NOISE_NODE] = {
        "input": {"required": {}},
        "python_module": f"custom_nodes.{VARIATION_NOISE_FILE.removesuffix('.py')}",
    }
    for name in ("CFGGuider", "KSamplerSelect", "BasicScheduler", "SamplerCustomAdvanced"):
        info.setdefault(name, {"input": {"required": {}}})
    return info


def _run(family: str, tmp_path: Path, *, listed: bool = True, **changes: Any):
    """One job of ``family`` through the backend: the prompt graph it sent and its manifest."""

    if family.startswith("qwen"):
        client = FakeComfyClient(info=object_info())
        backend, _client, manager, _ = qwen.make_backend(tmp_path, client)
        profile = TURBO if family == "qwen_turbo" else qwen.BASE
        job = qwen.request(tmp_path, profile, **changes)
    else:
        own = klein if family == "klein" else zimage
        info = klein.object_info() if family == "klein" else zimage.info()
        client = FakeComfyClient(info=info, stats=system_stats(), image_size=(1024, 1024))
        backend, manager = klein.make_backend(tmp_path, client)
        make = own.request if family == "klein" else own.zimage_request
        job = make(tmp_path, **changes)
    if listed:
        _with_node(client.info)
    manager.launched_owned_nodes = load_owned_nodes()
    result = backend.execute(Pipeline(), job)
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    return client.payloads[0]["prompt"], manifest


FAMILIES = ("klein", "zimage", "qwen", "qwen_turbo")


@pytest.mark.parametrize("family", FAMILIES)
def test_strength_zero_sends_the_same_graph_as_no_variation(family: str, tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    plain, first = _run(family, tmp_path / "a", listed=False)
    off = {"subseed": 99, "subseed_strength": 0.0}
    zero, second = _run(family, tmp_path / "b", listed=False, execution_config=off)
    assert zero == plain
    assert "actual_subseed" not in first and "actual_subseed" not in second


@pytest.mark.parametrize("family", FAMILIES)
def test_a_variation_is_in_the_graph_and_in_the_manifest(family: str, tmp_path: Path) -> None:
    graph, manifest = _run(family, tmp_path, execution_config=dict(VARIATION))
    (noise,) = [item for item in graph.values() if item["class_type"] == VARIATION_NOISE_NODE]
    assert noise["inputs"] == {"noise_seed": manifest["seed"], **VARIATION}
    classes = {item["class_type"] for item in graph.values()}
    assert "SamplerCustomAdvanced" in classes and not {"KSampler", "RandomNoise"} & classes
    assert VARIATION.items() <= manifest.items() and VARIATION.items() <= manifest["config"].items()
    assert manifest["actual_subseed"] == manifest["requested_subseed"] == 99


def test_an_unset_subseed_is_drawn_once_and_recorded(tmp_path: Path) -> None:
    asked = {"subseed": -1, "subseed_strength": 0.25}
    graph, manifest = _run("klein", tmp_path, execution_config=asked)
    (noise,) = [item for item in graph.values() if item["class_type"] == VARIATION_NOISE_NODE]
    assert manifest["requested_subseed"] == -1
    assert noise["inputs"]["subseed"] == manifest["actual_subseed"] >= 0


def test_a_comfyui_without_the_node_stops_the_job_and_names_it(tmp_path: Path) -> None:
    with pytest.raises(ComfyImageUnavailable, match=VARIATION_NOISE_NODE):
        _run("klein", tmp_path, listed=False, execution_config=dict(VARIATION))


# -- the graph and the values -------------------------------------------------------------------------------------------

KSAMPLER = {
    "7": {
        "class_type": "KSampler",
        "inputs": {
            "model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0], "latent_image": ["6", 0],
            "seed": 5, "steps": 8, "cfg": 4.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
        },
    },
    "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
}  # fmt: skip
EVIDENCE = {"seed_variation": {**VARIATION, "requested_subseed": 99, "node": VARIATION_NOISE_NODE}}


def test_a_ksampler_is_split_and_the_picture_still_comes_from_the_same_node() -> None:
    before = copy.deepcopy(KSAMPLER)
    varied = with_seed_variation(KSAMPLER, EVIDENCE)
    assert KSAMPLER == before and with_seed_variation(KSAMPLER, {}) is KSAMPLER
    assert varied["8"] == KSAMPLER["8"]
    sampler = varied["7"]
    assert sampler["class_type"] == "SamplerCustomAdvanced"
    used = {name: varied[link[0]] for name, link in sampler["inputs"].items() if link[0] in varied}
    assert used["noise"]["inputs"] == {"noise_seed": 5, **VARIATION}
    assert used["guider"]["inputs"]["cfg"] == 4.0
    assert used["sampler"]["inputs"] == {"sampler_name": "euler"}
    steps = {"model": ["1", 0], "scheduler": "simple", "steps": 8, "denoise": 1.0}
    assert used["sigmas"]["inputs"] == steps
    assert sampler["inputs"]["latent_image"] == ["6", 0]


def test_a_sampler_that_differs_when_split_is_refused() -> None:
    graph = copy.deepcopy(KSAMPLER)
    graph["7"]["inputs"]["sampler_name"] = "uni_pc"
    with pytest.raises(SeedVariationError, match="uni_pc"):
        with_seed_variation(graph, EVIDENCE)


@pytest.mark.parametrize(
    "bad",
    [
        {"subseed_strength": 1.5}, {"subseed_strength": -0.1}, {"subseed_strength": True},
        {"subseed_strength": float("nan")}, {"subseed": -2}, {"subseed": 2**64}, {"subseed": 1.5},
        {"seed_resize_from_h": 512}, {"seed_resize_from_w": 512},
    ],
)  # fmt: skip
def test_a_value_outside_the_rule_is_named(bad: dict[str, Any]) -> None:
    (problem,) = variation_problems(bad)
    assert problem.startswith(next(iter(bad)))
    assert variation_problems({"subseed": -1, "subseed_strength": 1, "seed_resize_from_w": 0}) == []
