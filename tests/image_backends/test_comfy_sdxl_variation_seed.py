"""COMFY-SDXL-SEED: variation seed, strength and seed resize on the ComfyUI SDXL leg (CPU only, no ComfyUI).

The reference below is written element by element from Forge's documented method, separately from the node.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from src.image_backends.comfy_image_graphs import SDXL_T2I, SDXL_T2I_VARIATION
from src.image_backends.comfy_sdxl_profile import SdxlComfyError, validate_sdxl_comfy_config
from src.video.owned_comfy_nodes import load_owned_nodes
from tests.helpers.comfy_image_fakes import FakeComfyClient, Pipeline, sdxl_object_info
from tests.helpers.owned_comfy_node import OWNED_NODES, load_owned_node
from tests.image_backends.test_comfy_sdxl_backend_381 import make_backend, request

FILE, CLASS = "stablenew_variation_noise.py", "StableNewVariationKSampler"


def _draw(seed: int, shape: tuple[int, ...]) -> np.ndarray:
    return np.random.RandomState(seed).standard_normal(shape)


def _reference_slerp(strength: float, low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """Per channel and column, the two height-long vectors are interpolated on the sphere."""

    out = np.empty_like(low)
    for c in range(low.shape[0]):
        for x in range(low.shape[2]):
            a, b = low[c, :, x], high[c, :, x]
            omega = math.acos(float(np.dot(a / np.linalg.norm(a), b / np.linalg.norm(b))))
            out[c, :, x] = (
                math.sin((1 - strength) * omega) * a + math.sin(strength * omega) * b
            ) / math.sin(omega)
    return out


def _reference_resized(shape, seed, other) -> np.ndarray:
    """``other`` centred on the seed's own noise of the target shape, element by element."""

    out = _draw(seed, shape)
    off_y, off_x = (shape[1] - other.shape[1]) // 2, (shape[2] - other.shape[2]) // 2
    for y in range(other.shape[1]):
        for x in range(other.shape[2]):
            if 0 <= y + off_y < shape[1] and 0 <= x + off_x < shape[2]:
                out[:, y + off_y, x + off_x] = other[:, y, x]
    return out


@pytest.fixture
def node(monkeypatch):
    return load_owned_node(OWNED_NODES / FILE, monkeypatch)


@pytest.mark.parametrize("strength", [0.05, 0.5, 1.0])
def test_variation_noise_is_a_slerp_of_the_two_seeds(node, strength: float) -> None:
    shape = (4, 8, 6)
    got = node.initial_noise(np, _draw, shape, 11, 22, strength, -1, -1)
    np.testing.assert_allclose(got, _reference_slerp(strength, _draw(11, shape), _draw(22, shape)))


@pytest.mark.parametrize("size", [(64, 48), (32, 96), (96, 32), (128, 128)])
@pytest.mark.parametrize("strength", [0.0, 0.3])
def test_seed_resize_pastes_the_centre_of_the_other_size(node, size, strength) -> None:
    shape, small = (4, 8, 8), (4, size[0] // 8, size[1] // 8)
    other = _draw(11, small)
    if strength:
        other = _reference_slerp(strength, other, _draw(22, small))
    got = node.initial_noise(np, _draw, shape, 11, 22, strength, size[0], size[1])
    np.testing.assert_allclose(got, _reference_resized(shape, 11, other))


def test_off_values_leave_the_seeds_own_noise_and_identical_seeds_stay_finite(node) -> None:
    shape = (4, 8, 8)
    for resize in ((-1, -1), (0, 0), (512, -1)):
        assert np.array_equal(
            node.initial_noise(np, _draw, shape, 11, 22, 0.0, *resize), _draw(11, shape)
        )
    np.testing.assert_allclose(
        node.initial_noise(np, _draw, shape, 11, 11, 0.4, -1, -1), _draw(11, shape)
    )


def test_torch_noise_is_the_same_cpu_stream_forge_and_ksampler_use(node) -> None:
    torch = pytest.importorskip("torch")
    shape = (4, 8, 8)
    own = torch.randn(shape, generator=torch.Generator("cpu").manual_seed(11))

    def draw(seed, size):
        return torch.randn(size, generator=torch.manual_seed(seed))

    assert torch.equal(node.initial_noise(torch, draw, shape, 11, 22, 0.0, -1, -1), own)
    mixed = node.initial_noise(torch, draw, shape, 11, 22, 0.5, -1, -1)
    reference = _reference_slerp(0.5, own.double().numpy(), draw(22, shape).double().numpy())
    np.testing.assert_allclose(mixed.numpy(), reference, rtol=1e-4, atol=1e-4)


def test_the_variation_graph_differs_from_the_plain_one_only_in_the_sampler_node() -> None:
    plain, varied = SDXL_T2I._template(), SDXL_T2I_VARIATION._template()
    assert set(plain) == set(varied)
    assert [key for key in plain if plain[key] != varied[key]] == ["7"]
    assert varied["7"]["class_type"] == CLASS
    assert plain["7"]["inputs"].items() <= varied["7"]["inputs"].items()


def _client() -> FakeComfyClient:
    info = sdxl_object_info()
    info[CLASS] = {
        "input": {"required": dict(info["KSampler"]["input"]["required"])},
        "python_module": "custom_nodes.stablenew_variation_noise",
    }
    return FakeComfyClient(info=info)


def _variation_request(tmp_path: Path, **values):
    return request(tmp_path, stage_config={"model": request(tmp_path).selected_model}, **values)


def test_a_variation_job_queues_the_node_and_saves_its_seeds(tmp_path: Path) -> None:
    values = {"subseed": 99, "subseed_strength": 0.25, "seed_resize_from_h": 512}
    values["seed_resize_from_w"] = 768
    backend, client, manager, _ = make_backend(tmp_path, client=_client())
    manager.launched_owned_nodes = load_owned_nodes()

    result = backend.execute(Pipeline(), _variation_request(tmp_path, execution_config=values))

    node = client.payloads[0]["prompt"]["7"]
    assert node["class_type"] == CLASS
    assert values.items() <= node["inputs"].items() and node["inputs"]["seed"] == 1234
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert values.items() <= manifest.items() and values.items() <= manifest["config"].items()
    assert manifest["actual_subseed"] == manifest["requested_subseed"] == 99
    assert manifest["all_subseeds"] == [99]
    assert manifest["comfy_sdxl"]["graph"]["graph_id"] == "sdxl_t2i_variation"


def test_strength_zero_queues_the_plain_graph_and_records_a_drawn_subseed(tmp_path: Path) -> None:
    backend, client, _, _ = make_backend(tmp_path)
    config = {"subseed": -1, "subseed_strength": 0.0, "seed_resize_from_h": -1}

    result = backend.execute(Pipeline(), _variation_request(tmp_path, execution_config=config))

    assert client.payloads[0]["prompt"]["7"]["class_type"] == "KSampler"
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["requested_subseed"] == -1 and manifest["actual_subseed"] >= 0


def test_a_comfy_without_the_launched_node_queues_nothing(tmp_path: Path) -> None:
    backend, client, _, _ = make_backend(tmp_path, client=_client())  # nothing launched by us
    with pytest.raises(Exception, match=CLASS):
        backend.execute(
            Pipeline(), _variation_request(tmp_path, execution_config={"subseed_strength": 0.5})
        )
    assert client.payloads == []


@pytest.mark.parametrize(
    "values",
    [{"subseed_strength": 1.5}, {"subseed": 2**32}, {"seed_resize_from_h": 4}],
)
def test_values_the_node_cannot_take_are_refused(values) -> None:
    with pytest.raises(SdxlComfyError):
        validate_sdxl_comfy_config({"txt2img": values})
