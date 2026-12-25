"""VIDEO-05A: the SVI 2.0 Pro conditioning node and the experimental A14B version 1.15.0.

Deterministic and GPU-free. Hosted CI has no torch, so the node runs on a numpy stand-in for the few torch calls it
makes. It shows nothing about whether SVI 2.0 Pro keeps a face steady.
"""

from __future__ import annotations

import dataclasses
import hashlib
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

from src.app.phone_control.clip_files import file_controls
from src.video.comfy_output_descriptors import latent_output_provenance
from src.video.comfy_workflow_backend import ComfyWorkflowVideoBackend
from src.video.owned_comfy_nodes import load_owned_nodes, repository_node_bytes
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID
from src.video.workflow_catalog_wan_a14b_svi_pro import (
    WAN_A14B_SVI_PRO_FILE,
    WAN_A14B_SVI_PRO_LORA_FILES,
    WAN_A14B_SVI_PRO_NODE,
    WAN_A14B_SVI_PRO_STOCK_NODES,
    WAN_A14B_SVI_PRO_VERSION,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_controls import operator_controls, resolve_operator_controls
from src.video.workflow_input_integrity import verify_exact_dispatch_inputs
from src.video.workflow_registry import build_default_workflow_registry
from tests.helpers.owned_comfy_node import OWNED_NODES, load_owned_node
from tests.video.test_vid_clip_370_candidate_specs import _a14b_request

PADDING = 3.0  # what the stand-in latent format returns for "zeros"


class _Array(np.ndarray):
    """A numpy array with the two tensor methods the node calls."""

    def to(self, other: Any) -> _Array:
        return self.astype(other.dtype).view(_Array)

    def mean(self, dim: Any = None, keepdim: bool = False, **_: Any) -> _Array:
        return np.asarray(np.asarray(self).mean(axis=dim, keepdims=keepdim)).view(_Array)


def _tensor(value: Any) -> _Array:
    return np.asarray(value, dtype=np.float32).view(_Array)


def _fake_torch() -> ModuleType:
    module = ModuleType("torch")
    module.ones = lambda shape, device=None, dtype=None: _tensor(np.ones(shape))  # type: ignore[attr-defined]
    module.zeros = lambda shape, device=None, dtype=None: _tensor(np.zeros(shape))  # type: ignore[attr-defined]
    module.cat = lambda parts, dim=0: np.concatenate(parts, axis=dim).view(_Array)  # type: ignore[attr-defined]
    return module


class _Wan21:
    def process_out(self, latent: Any) -> Any:
        return latent + PADDING


@pytest.fixture
def node(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.setitem(sys.modules, "torch", _fake_torch())
    return load_owned_node(
        OWNED_NODES / WAN_A14B_SVI_PRO_FILE,
        monkeypatch,
        comfy={"comfy.latent_formats": {"Wan21": _Wan21}},
    )


def _anchor() -> dict[str, Any]:
    return {"samples": _tensor(np.full((1, 16, 1, 4, 6), 1.0))}


def _previous(frames: int = 21, height: int = 4, width: int = 6) -> dict[str, Any]:
    """Each latent frame holds its own index, so the test sees which one was carried."""

    values = np.arange(frames, dtype=np.float32).reshape(1, 1, frames, 1, 1)
    return {"samples": _tensor(np.broadcast_to(values, (1, 16, frames, height, width)))}


def _run(
    node: ModuleType, *, length: int = 81, motion: int = 1, prev: Any = None, **extra: Any
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], int]:
    positive, negative, latent, trim = node.StableNewSVIProConditioning().condition(
        [["p", {"keep": 1}]],
        [["n", {}]],
        _anchor(),
        length,
        motion,
        prev_samples=prev,
        **extra,
    )
    assert positive[0][0] == "p" and positive[0][1]["keep"] == 1 and negative[0][0] == "n"
    return positive[0][1], negative[0][1], latent, trim


# --- the node (no ComfyUI, no torch) --------------------------------------------------------------------------------


def test_the_node_file_is_listed_for_the_managed_runtime_at_its_hash() -> None:
    path = OWNED_NODES / WAN_A14B_SVI_PRO_FILE
    assert (
        load_owned_nodes()[WAN_A14B_SVI_PRO_FILE]
        == hashlib.sha256(repository_node_bytes(path)).hexdigest()
    )


def test_a_first_segment_is_the_anchor_then_padding_with_only_frame_0_given(node) -> None:
    positive, negative, latent, trim = _run(node)

    concat, mask = positive["concat_latent_image"], positive["concat_mask"]
    assert concat.shape == (1, 16, 21, 4, 6) and mask.shape == (1, 1, 21, 4, 6)
    assert (concat[:, :, 0] == 1.0).all()
    assert concat[:, :, 1:].shape[2] == 20 and (concat[:, :, 1:] == PADDING).all()
    assert (mask[:, :, 0] == 0.0).all() and (mask[:, :, 1:] == 1.0).all()  # ComfyUI: 0 is given
    assert latent["samples"].shape == (1, 16, 21, 4, 6) and not latent["samples"].any()
    assert trim == 20
    assert np.array_equal(negative["concat_latent_image"], concat)
    assert np.array_equal(negative["concat_mask"], mask)


def test_a_continuation_carries_the_last_latent_frame_and_still_gives_only_frame_0(node) -> None:
    positive, _negative, latent, trim = _run(node, prev=_previous())

    concat, mask = positive["concat_latent_image"], positive["concat_mask"]
    assert concat.shape == (1, 16, 21, 4, 6) and latent["samples"].shape == (1, 16, 21, 4, 6)
    assert (concat[:, :, 0] == 1.0).all() and (concat[:, :, 1] == 20.0).all()
    assert concat[:, :, 2:].shape[2] == 19 and (concat[:, :, 2:] == PADDING).all()
    assert (mask[:, :, 0] == 0.0).all() and (mask[:, :, 1:] == 1.0).all()
    assert trim == 20


def test_trimming_by_trim_amount_leaves_exactly_the_frames_the_next_segment_carries(node) -> None:
    positive, _negative, latent, trim = _run(node, motion=2, prev=_previous())

    concat = positive["concat_latent_image"]
    assert (concat[:, :, 1] == 19.0).all() and (concat[:, :, 2] == 20.0).all()
    assert (concat[:, :, 3:] == PADDING).all()
    assert trim == 19 and latent["samples"].shape[2] - trim == 2


def test_motion_gain_off_changes_nothing(node) -> None:
    carried = _tensor(np.random.default_rng(1).standard_normal((1, 16, 1, 4, 6)))
    assert node.apply_motion_gain(carried, _anchor()["samples"], 1.0) is carried

    prev = {"samples": _tensor(np.random.default_rng(2).standard_normal((1, 16, 5, 4, 6)))}
    omitted = _run(node, prev=prev)[0]
    one = _run(node, prev=prev, motion_gain=1.0)[0]
    assert np.array_equal(omitted["concat_latent_image"], one["concat_latent_image"])
    assert np.array_equal(omitted["concat_latent_image"][:, :, 1:2], prev["samples"][:, :, -1:])
    # a first segment has nothing to carry, so the gain has nothing to act on
    assert np.array_equal(
        _run(node)[0]["concat_latent_image"],
        _run(node, motion_gain=1.5)[0]["concat_latent_image"],
    )


def test_motion_gain_scales_the_difference_from_the_anchor_and_keeps_each_channels_mean(
    node,
) -> None:
    anchor = _anchor()["samples"]
    carried = _tensor(np.random.default_rng(4).standard_normal((1, 16, 1, 4, 6)))
    out = node.apply_motion_gain(carried, anchor, 1.5)

    difference = np.asarray(carried) - np.asarray(anchor)
    level = difference.mean(axis=(-2, -1), keepdims=True)
    assert np.allclose(np.asarray(out), np.asarray(carried) + 0.5 * (difference - level), atol=1e-5)
    assert np.allclose(
        np.asarray(out).mean(axis=(-2, -1)), np.asarray(carried).mean(axis=(-2, -1)), atol=1e-5
    )
    assert not np.allclose(np.asarray(out), np.asarray(carried))


def test_latents_that_do_not_fit_are_refused(node) -> None:
    with pytest.raises(node.SVIProRefused, match="same size"):
        _run(node, prev=_previous(width=8))
    with pytest.raises(node.SVIProRefused, match="fewer than"):
        _run(node, motion=2, prev=_previous(frames=1))
    with pytest.raises(node.SVIProRefused, match="previous latent"):
        _run(node, prev={"samples": _tensor(np.zeros((1, 16, 4, 6)))})
    with pytest.raises(node.SVIProRefused, match="too short"):
        _run(node, length=1)
    condition = node.StableNewSVIProConditioning().condition
    with pytest.raises(node.SVIProRefused, match="one picture"):
        condition([], [], {"samples": _tensor(np.zeros((1, 16, 2, 4, 6)))}, 81, 1)
    with pytest.raises(node.SVIProRefused, match="anchor latent"):
        condition([], [], {}, 81, 1)


# --- the experimental version 1.15.0 --------------------------------------------------------------------------------


def _spec(version: str = WAN_A14B_SVI_PRO_VERSION):
    return build_default_workflow_registry().get(WAN_A14B_ID, version, allow_experimental=True)


def _request(tmp: Path, controls: dict[str, Any] | None = None):
    frozen = resolve_operator_controls(_spec(), {"operator_controls": controls or {}})
    request = _a14b_request(tmp, version=WAN_A14B_SVI_PRO_VERSION)
    return dataclasses.replace(
        request, stage_config={**request.stage_config, "operator_controls": frozen}
    )


def _graph(tmp: Path, controls: dict[str, Any] | None = None) -> dict[str, Any]:
    return WorkflowCompiler().compile(_spec(), _request(tmp, controls)).backend_payload["prompt"]


def _latent(tmp: Path, content: bytes = b"latent") -> Path:
    path = tmp / "previous_00001_.latent"
    path.write_bytes(content)
    return path


def test_1_15_0_is_registered_experimental_and_the_default_is_untouched() -> None:
    registry = build_default_workflow_registry()
    spec = _spec()
    assert spec.is_experimental and spec.backend_defaults["make_video_default"] is False
    with pytest.raises(KeyError, match="explicit experimental opt-in"):
        registry.get(WAN_A14B_ID, WAN_A14B_SVI_PRO_VERSION)
    assert "NOT QUALIFIED" in spec.backend_defaults["provenance"]["qualification"]
    plain = registry.get(WAN_A14B_ID, "1.0.0")
    assert "optional_prompt_nodes" not in plain.backend_defaults
    assert not any(
        n["class_type"] == WAN_A14B_SVI_PRO_NODE
        for n in plain.backend_defaults["prompt_template"].values()
    )


def test_1_15_0_pins_the_two_pro_loras_and_declares_the_owned_and_stock_nodes() -> None:
    spec = _spec()
    files = spec.backend_defaults["provenance"]["files"]
    for _id, name, _loader, digest, _repo, _revision in WAN_A14B_SVI_PRO_LORA_FILES:
        assert len(digest) == 64 and files[name] == digest
        assert name in [
            d.locator for d in spec.dependency_specs if d.dependency_kind == "model_file"
        ]
    owned = [d for d in spec.dependency_specs if d.dependency_kind == "owned_node"]
    assert [(d.locator, d.version_hint) for d in owned] == [
        (WAN_A14B_SVI_PRO_NODE, WAN_A14B_SVI_PRO_FILE)
    ]
    stock = {d.locator for d in spec.dependency_specs if d.dependency_kind == "stock_node"}
    assert set(WAN_A14B_SVI_PRO_STOCK_NODES) <= stock and "WanImageToVideo" not in stock


def test_a_first_clip_has_no_latent_loader_and_still_writes_its_last_latent(tmp_path) -> None:
    graph = _graph(tmp_path)

    assert not any(n["class_type"] == "LoadLatent" for n in graph.values())
    conditioning = graph["10"]
    assert conditioning["class_type"] == WAN_A14B_SVI_PRO_NODE
    assert "prev_samples" not in conditioning["inputs"]
    assert conditioning["inputs"]["motion_gain"] == 1.0
    assert conditioning["inputs"]["motion_latent_frames"] == 1
    # the anchor is the job's own source picture, sized like the clip
    encode = graph[conditioning["inputs"]["anchor_latent"][0]]
    assert encode["class_type"] == "VAEEncode"
    scale = graph[encode["inputs"]["pixels"][0]]
    assert scale["class_type"] == "ImageScale" and scale["inputs"]["image"] == ["9", 0]
    trimmed = graph["25"]
    assert trimmed["class_type"] == "TrimVideoLatent"
    assert trimmed["inputs"] == {"samples": ["14", 0], "trim_amount": ["10", 3]}
    assert graph["26"]["class_type"] == "SaveLatent"
    assert graph["26"]["inputs"]["samples"] == ["25", 0]


def test_a_continuation_loads_the_previous_latent_file(tmp_path) -> None:
    latent = _latent(tmp_path)
    graph = _graph(tmp_path, {"svi_prev_latents": str(latent)})

    loader = graph[graph["10"]["inputs"]["prev_samples"][0]]
    assert loader["class_type"] == "LoadLatent" and loader["inputs"]["latent"] == str(latent)


def test_the_latent_file_is_hashed_at_admission_and_refused_if_it_changed(tmp_path) -> None:
    latent = _latent(tmp_path)
    request = _request(tmp_path, {"svi_prev_latents": str(latent)})
    frozen = request.stage_config["operator_controls"]
    assert frozen["svi_prev_latents_sha256"] == hashlib.sha256(b"latent").hexdigest()

    latent.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Input latent file changed"):
        verify_exact_dispatch_inputs(_spec(), request)
    with pytest.raises(ValueError, match="not found"):
        _request(tmp_path, {"svi_prev_latents": str(tmp_path / "no.latent")})


def test_the_latent_is_optional_and_is_not_offered_as_a_phone_video_file() -> None:
    by_name = {c["name"]: c for c in operator_controls(_spec())}
    assert by_name["svi_prev_latents"]["latent_file"] is True
    assert not by_name["svi_prev_latents"]["required"]
    assert by_name["svi_motion_gain"]["default"] == 1.0
    assert not any(c.get("file") for c in by_name.values())
    assert file_controls(_spec()) == []


def test_the_written_latent_is_copied_into_the_run_folder_and_recorded(tmp_path) -> None:
    class _Client:
        def download_view(self, name: str, target: Path, **_: Any) -> Path:
            target.write_bytes(b"latent")
            return target

    entry = {
        "outputs": {
            "26": {
                "latents": [
                    {"filename": "a_00001_.latent", "subfolder": "stablenew", "type": "output"}
                ]
            }
        }
    }
    localized = ComfyWorkflowVideoBackend._localize_comfy_outputs(_Client(), entry, tmp_path)
    paths = latent_output_provenance(localized, {"output_dir": str(tmp_path)})["latent_paths"]

    assert paths == [str((tmp_path / "a_00001_.latent").resolve())]
    assert Path(paths[0]).read_bytes() == b"latent"
    assert latent_output_provenance({"outputs": {}}, {}) == {}
