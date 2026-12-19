"""VIDEO-10A: the Time-to-Move node, the drag-video maker and the experimental A14B version 1.12.0.

Deterministic and GPU-free: node arithmetic on numpy arrays, the maker's frames and masks, and the compiled graph. It
shows nothing about whether Wan 2.2 A14B (4-step) follows a drag video.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from src.video.drag_video_maker import (
    DragRefused,
    fill_hole,
    main,
    make_drag_clip,
    sample_path,
    write_clip,
)
from src.video.owned_comfy_nodes import load_owned_nodes, repository_node_bytes
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID
from src.video.workflow_catalog_wan_a14b_ttm import (
    WAN_A14B_TTM_FILE,
    WAN_A14B_TTM_NODE,
    WAN_A14B_TTM_STOCK_NODES,
    WAN_A14B_TTM_VERSION,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_controls import operator_controls, resolve_operator_controls
from src.video.workflow_registry import build_default_workflow_registry
from tests.helpers.owned_comfy_node import (
    ALLOWED_IMPORTS,
    OWNED_NODES,
    imported_packages,
    load_owned_node,
)
from tests.video.test_vid_clip_370_candidate_specs import _a14b_request


@pytest.fixture
def ttm(monkeypatch: pytest.MonkeyPatch):
    return load_owned_node(OWNED_NODES / WAN_A14B_TTM_FILE, monkeypatch)


# --- the node's arithmetic (no ComfyUI) -----------------------------------------------------------------------------


def test_the_node_file_imports_nothing_outside_the_allowed_packages_and_is_listed_at_its_hash() -> (
    None
):
    path = OWNED_NODES / WAN_A14B_TTM_FILE
    assert imported_packages(path) <= ALLOWED_IMPORTS
    assert (
        load_owned_nodes()[WAN_A14B_TTM_FILE]
        == hashlib.sha256(repository_node_bytes(path)).hexdigest()
    )
    header = path.read_text(encoding="utf-8")[:2500]
    assert (
        "arXiv 2511.08633" in header and "Apache License" in header and "time-to-move/TTM" in header
    )


def test_clock_regions_follow_sigma(ttm) -> None:
    assert [ttm.clock_weight(s, 0.99, 0.9) for s in (1.0, 0.99, 0.9375, 0.9, 0.5)] == [
        "all",
        "mask",
        "mask",
        "none",
        "none",
    ]
    assert ttm.clock_weight(0.01, 0.99, 0.0) == "mask"  # strong 0 holds the subject to the end


@pytest.mark.parametrize("weak,strong", [(800, 900), (1001, 0), (500, -1)])
def test_a_strong_clock_later_than_the_weak_one_or_out_of_range_is_refused(
    ttm, weak, strong
) -> None:
    with pytest.raises(ttm.TimeToMoveRefused, match="strong"):
        ttm.check_clocks(weak, strong)
    assert ttm.check_clocks(990, 900) == (0.99, 0.9)


def test_the_latent_mask_keeps_frame_0_then_every_fourth_frame_and_resizes_by_nearest(ttm) -> None:
    pixel = np.zeros((9, 16, 16), dtype=np.float32)  # 9 frames -> 3 latent frames
    for frame in range(9):
        pixel[frame, :, :] = frame / 8  # frame value says which frame it came from
    out = ttm.latent_mask(pixel, 3, 2, 4)
    assert out.shape == (1, 1, 3, 2, 4)
    # frames 0, 1, 5 are picked: values 0, 0.125, 0.625 -> binarised at 0.5 -> 0, 0, 1
    assert out[0, 0, :, 0, 0].tolist() == [0.0, 0.0, 1.0]
    square = np.zeros((1, 8, 8), dtype=np.float32)
    square[0, :4, :4] = 1.0
    assert ttm.latent_mask(square, 1, 2, 2)[0, 0, 0].tolist() == [[1.0, 0.0], [0.0, 0.0]]


def test_a_mask_with_the_wrong_frame_count_or_shape_is_refused(ttm) -> None:
    with pytest.raises(ttm.TimeToMoveRefused, match="expected"):
        ttm.latent_mask(np.zeros((10, 8, 8), dtype=np.float32), 3, 1, 1)
    with pytest.raises(ttm.TimeToMoveRefused, match="frames, height, width"):
        ttm.latent_mask(np.zeros((9, 8), dtype=np.float32), 3, 1, 1)


def test_blend_puts_the_reference_in_only_where_the_region_says(ttm) -> None:
    denoised, reference = np.full((1, 2, 1, 1, 2), 5.0), np.full((1, 2, 1, 1, 2), 1.0)
    mask = np.array([[[[[1.0, 0.0]]]]])
    assert ttm.blend(denoised, reference, mask, "none") is denoised
    assert ttm.blend(denoised, reference, mask, "mask")[0, 0, 0, 0].tolist() == [1.0, 5.0]
    assert ttm.blend(denoised, reference, mask, "all")[0, 0, 0, 0].tolist() == [1.0, 1.0]
    assert denoised[0, 0, 0, 0].tolist() == [5.0, 5.0]  # the prediction is never changed in place


def test_a_reference_or_mask_that_does_not_fit_the_clip_is_refused(ttm) -> None:
    clip, mask = np.zeros((1, 16, 3, 4, 4)), np.zeros((1, 1, 3, 4, 4))
    ttm.check_fit(np.zeros((1, 16, 3, 4, 4)), clip, mask)
    for reference, lmask in (
        (np.zeros((1, 16, 5, 4, 4)), mask),
        (np.zeros((1, 16, 3, 4, 4)), np.zeros((1, 1, 3, 4, 8))),
        (np.zeros((16, 3, 4, 4)), mask),
    ):
        with pytest.raises(ttm.TimeToMoveRefused):
            ttm.check_fit(reference, clip, lmask)


class _Model:
    def __init__(self) -> None:
        self.hooks: list[Any] = []

    def clone(self) -> _Model:
        return self

    def set_model_sampler_post_cfg_function(self, hook: Any) -> None:
        self.hooks.append(hook)

    @staticmethod
    def process_latent_in(latent: Any) -> Any:
        return latent * 2.0  # a stand-in for the model's latent scale


def test_the_hook_holds_the_whole_frame_then_the_mask_and_the_euler_path_stays_on_the_noised_reference(
    ttm,
) -> None:
    """Flow sampling with euler: x stays at (1 - s) * ref + s * noise wherever the reference rules."""

    rng = np.random.default_rng(3)
    shape = (1, 4, 2, 2, 2)
    noise = rng.standard_normal(shape)
    reference = rng.standard_normal(shape)
    pixel_mask = np.zeros((5, 4, 4), dtype=np.float32)
    pixel_mask[:, :2, :2] = 1.0  # the top-left latent pixel is the subject
    model = _Model()
    (patched,) = ttm.StableNewTimeToMove().apply(
        model, {"samples": reference}, pixel_mask, weak_sigma_milli=990, strong_sigma_milli=900
    )
    assert patched is model and len(model.hooks) == 1
    hook = model.hooks[0]
    ref = reference * 2.0
    mask = np.zeros(shape)
    mask[..., 0, 0] = 1.0
    sigmas = [1.0, 0.9375, 0.8333, 0.625, 0.0]
    x = noise.copy()  # sigma 1.0: the sampler's own noise
    for s, s_next in zip(sigmas, sigmas[1:], strict=False):
        model_says = rng.standard_normal(shape)  # whatever the network predicts
        denoised = hook({"denoised": model_says, "sigma": np.array([s]), "model": model})
        if s > 0.99:
            assert np.allclose(denoised, ref)
        elif s > 0.9:
            assert np.allclose(denoised * mask, ref * mask) and np.allclose(
                denoised * (1 - mask), model_says * (1 - mask)
            )
        else:
            assert np.array_equal(denoised, model_says)
        x_next = x + (x - denoised) / s * (s_next - s)  # euler on the flow
        if s > 0.9:  # subject held through sigma 0.9375
            assert np.allclose(
                (x_next * mask)[mask > 0], (((1 - s_next) * ref + s_next * noise) * mask)[mask > 0]
            )
        x = x_next


def test_apply_refuses_a_reference_that_is_not_a_video_latent_or_bad_clocks(ttm) -> None:
    node, mask = ttm.StableNewTimeToMove(), np.zeros((1, 8, 8), dtype=np.float32)
    with pytest.raises(ttm.TimeToMoveRefused, match="video latent"):
        node.apply(_Model(), {"samples": np.zeros((1, 4, 8, 8))}, mask, 990, 900)
    with pytest.raises(ttm.TimeToMoveRefused, match="video latent"):
        node.apply(_Model(), "not a latent", mask, 990, 900)
    with pytest.raises(ttm.TimeToMoveRefused, match="strong"):
        node.apply(_Model(), {"samples": np.zeros((1, 4, 1, 1, 1))}, mask, 500, 900)


# --- the drag-video maker -------------------------------------------------------------------------------------------


def _scene() -> tuple[np.ndarray, np.ndarray]:
    picture = np.zeros((16, 24, 3), dtype=np.uint8)
    picture[:, :, 2] = 40  # blue backdrop
    picture[6:10, 4:8] = (200, 10, 10)  # a red square, the subject
    cutout = np.zeros((16, 24), dtype=bool)
    cutout[6:10, 4:8] = True
    return picture, cutout


def test_the_path_runs_from_its_first_to_its_last_point_and_eases_in_and_out() -> None:
    eased = sample_path([(0, 0), (10, 0), (10, 10)], 9)
    flat = sample_path([(0, 0), (10, 0), (10, 10)], 9, ease=False)
    assert eased[0] == flat[0] == (0.0, 0.0) and eased[-1] == flat[-1] == (10.0, 10.0)
    assert flat[4] == pytest.approx((10.0, 0.0))  # half the length is the corner
    assert eased[1][0] < flat[1][0]  # starts gently
    assert sample_path([(3, 3), (3, 3)], 4) == [(3.0, 3.0)] * 4


def test_bad_paths_are_refused() -> None:
    with pytest.raises(DragRefused, match="2 points"):
        sample_path([(0, 0)], 5)
    with pytest.raises(DragRefused, match="2 frames"):
        sample_path([(0, 0), (1, 1)], 1)


def test_the_hole_is_filled_from_its_nearest_neighbours_without_wrapping() -> None:
    picture = np.zeros((4, 6, 3), dtype=np.uint8)
    picture[:, :3] = (10, 10, 10)
    picture[:, 3:] = (200, 200, 200)
    hole = np.zeros((4, 6), dtype=bool)
    hole[:, 2:4] = True  # the hole spans the colour boundary
    filled = fill_hole(picture, hole)
    assert not np.any(filled == 0)
    assert (filled[:, 2] == 10).all() and (filled[:, 3] == 200).all()
    edge = np.zeros((4, 6), dtype=bool)
    edge[:, 0] = True  # a hole on the left edge is not filled from the right edge
    assert (fill_hole(picture, edge)[:, 0] == 10).all()
    with pytest.raises(DragRefused, match="whole picture"):
        fill_hole(picture, np.ones((4, 6), dtype=bool))


def test_frame_0_is_the_picture_and_the_mask_follows_the_moved_region() -> None:
    picture, cutout = _scene()
    clip = make_drag_clip(picture, cutout, [(5, 7), (17, 7)], 9, ease=False)

    assert len(clip.frames) == len(clip.masks) == 9
    assert np.array_equal(clip.frames[0], picture) and np.array_equal(clip.masks[0], cutout)
    assert clip.offsets[0] == (0, 0) and clip.offsets[-1] == (12, 0)
    last = clip.frames[-1]
    assert (last[6:10, 16:20] == (200, 10, 10)).all()  # the square arrived
    assert (last[6:10, 4:8] == (0, 0, 40)).all()  # and the hole it left is backdrop, not red
    assert clip.masks[-1][6:10, 16:20].all() and clip.masks[-1].sum() == 16
    for mask, frame in zip(clip.masks, clip.frames, strict=True):
        assert mask.dtype == bool and frame.dtype == np.uint8 and frame.shape == picture.shape


def test_a_region_dragged_out_of_the_frame_keeps_its_visible_part_only() -> None:
    picture, cutout = _scene()
    clip = make_drag_clip(picture, cutout, [(0, 0), (-6, 0)], 5, ease=False)
    assert clip.masks[-1].sum() == 8  # columns 4..7 moved 6 left: only 2 of 4 columns remain
    assert make_drag_clip(picture, cutout, [(0, 0), (500, 0)], 3).masks[-1].sum() == 0


def test_the_same_inputs_make_the_same_clip() -> None:
    picture, cutout = _scene()
    first = make_drag_clip(picture, cutout, [(0, 0), (6, 3)], 5)
    second = make_drag_clip(picture, cutout, [(0, 0), (6, 3)], 5)
    assert all(np.array_equal(a, b) for a, b in zip(first.frames, second.frames, strict=True))


def test_bad_pictures_and_cutouts_are_refused() -> None:
    picture, cutout = _scene()
    with pytest.raises(DragRefused, match="empty"):
        make_drag_clip(picture, np.zeros_like(cutout), [(0, 0), (1, 1)], 5)
    with pytest.raises(DragRefused, match="picture's size"):
        make_drag_clip(picture, cutout[:, :-1], [(0, 0), (1, 1)], 5)
    with pytest.raises(DragRefused, match="uint8"):
        make_drag_clip(picture.astype(np.float32), cutout, [(0, 0), (1, 1)], 5)


def test_the_clip_is_written_as_two_videos_of_the_same_length(tmp_path: Path) -> None:
    cv2 = pytest.importorskip("cv2")

    picture, cutout = _scene()
    clip = make_drag_clip(picture, cutout, [(0, 0), (8, 0)], 9)
    paths = write_clip(clip, tmp_path / "out")
    for name in ("drag", "mask"):
        video = cv2.VideoCapture(str(paths[name]))
        assert int(video.get(cv2.CAP_PROP_FRAME_COUNT)) == 9
        assert (
            int(video.get(cv2.CAP_PROP_FRAME_WIDTH)),
            int(video.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        ) == (24, 16)
        video.release()


def test_the_command_line_writes_both_files_and_reports_a_refusal_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("cv2")
    from PIL import Image

    picture, cutout = _scene()
    Image.fromarray(picture).save(tmp_path / "p.png")
    Image.fromarray((cutout * 255).astype(np.uint8)).save(tmp_path / "c.png")
    assert (
        main(
            [
                str(tmp_path / "p.png"),
                str(tmp_path / "c.png"),
                "5,7;13,7",
                str(tmp_path / "o"),
                "--frames",
                "9",
            ]
        )
        == 0
    )
    assert (tmp_path / "o" / "drag.mp4").is_file() and (tmp_path / "o" / "mask.mp4").is_file()
    assert (
        main([str(tmp_path / "p.png"), str(tmp_path / "c.png"), "5,7", str(tmp_path / "o2")]) == 2
    )
    assert "2 points" in capsys.readouterr().out


# --- the experimental version 1.12.0 ---------------------------------------------------------------------------------


def _spec(version: str = WAN_A14B_TTM_VERSION):
    return build_default_workflow_registry().get(WAN_A14B_ID, version, allow_experimental=True)


def _compiled(tmp: Path, controls: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = _spec()
    request = _a14b_request(tmp, version=WAN_A14B_TTM_VERSION)
    (tmp / "drag.mp4").write_bytes(b"drag")
    (tmp / "mask.mp4").write_bytes(b"mask")
    request.stage_config["operator_controls"] = resolve_operator_controls(
        spec,
        {
            "operator_controls": {
                "ttm_video": str(tmp / "drag.mp4"),
                "ttm_mask": str(tmp / "mask.mp4"),
                **(controls or {}),
            }
        },
    )
    return WorkflowCompiler().compile(spec, request).backend_payload["prompt"]


def test_1_12_0_is_registered_experimental_and_the_default_is_untouched() -> None:
    registry = build_default_workflow_registry()
    spec = _spec()
    assert spec.is_experimental and spec.backend_defaults["make_video_default"] is False
    with pytest.raises(KeyError, match="explicit experimental opt-in"):
        registry.get(WAN_A14B_ID, WAN_A14B_TTM_VERSION)
    assert WAN_A14B_TTM_VERSION in registry.list_versions(WAN_A14B_ID)
    assert "NOT QUALIFIED" in spec.backend_defaults["provenance"]["qualification"]
    plain = registry.get(WAN_A14B_ID, "1.0.0")
    assert not any(
        n["class_type"] == WAN_A14B_TTM_NODE
        for n in plain.backend_defaults["prompt_template"].values()
    )


def test_1_12_0_declares_the_owned_node_the_stock_nodes_and_two_required_video_inputs() -> None:
    spec = _spec()
    owned = [d for d in spec.dependency_specs if d.dependency_kind == "owned_node"]
    assert [(d.locator, d.version_hint) for d in owned] == [(WAN_A14B_TTM_NODE, WAN_A14B_TTM_FILE)]
    stock = {d.locator for d in spec.dependency_specs if d.dependency_kind == "stock_node"}
    assert set(WAN_A14B_TTM_STOCK_NODES) <= stock
    bindings = {b.binding_name: b for b in spec.input_bindings}
    assert bindings["ttm_video"].required and bindings["ttm_mask"].required
    assert bindings["ttm_video"].source_field == "stage_config.operator_controls.ttm_video"
    assert bindings["ttm_mask"].source_field == "stage_config.operator_controls.ttm_mask"


def test_each_expert_samples_through_the_node_with_the_same_reference_mask_and_clocks(
    tmp_path: Path,
) -> None:
    graph = _compiled(tmp_path, {"ttm_weak_milli": 970, "ttm_strong_milli": 850})

    patches = {k: n["inputs"] for k, n in graph.items() if n["class_type"] == WAN_A14B_TTM_NODE}
    assert len(patches) == 2
    for inputs in patches.values():
        assert (inputs["weak_sigma_milli"], inputs["strong_sigma_milli"]) == (970, 850)
    assert len({(tuple(i["reference"]), tuple(i["mask"])) for i in patches.values()}) == 1
    assert {graph[k]["inputs"]["model"][0] for k in ("13", "14")} == set(patches)
    # the node sits on each expert's ModelSamplingSD3 output
    assert {tuple(i["model"]) for i in patches.values()} == {("5", 0), ("6", 0)}


def test_the_reference_is_the_encoded_drag_video_and_the_mask_its_red_channel(
    tmp_path: Path,
) -> None:
    graph = _compiled(tmp_path)
    patch = next(n["inputs"] for n in graph.values() if n["class_type"] == WAN_A14B_TTM_NODE)
    encode = graph[patch["reference"][0]]
    assert encode["class_type"] == "VAEEncode" and encode["inputs"]["vae"] == ["8", 0]
    ref_video = graph[
        graph[graph[encode["inputs"]["pixels"][0]]["inputs"]["input"][0]]["inputs"]["video"][0]
    ]
    assert ref_video["class_type"] == "LoadVideo" and ref_video["inputs"]["file"].endswith(
        "drag.mp4"
    )
    to_mask = graph[patch["mask"][0]]
    assert to_mask["class_type"] == "ImageToMask" and to_mask["inputs"]["channel"] == "red"
    mask_video = graph[
        graph[graph[to_mask["inputs"]["image"][0]]["inputs"]["input"][0]]["inputs"]["video"][0]
    ]
    assert mask_video["inputs"]["file"].endswith("mask.mp4")
    # both are resized to the clip's own size, as the start image conditioning is
    sizes = [n["inputs"] for n in graph.values() if n["class_type"] == "ResizeImageMaskNode"]
    assert len(sizes) == 2 and all(
        s["resize_type.width"] == graph["10"]["inputs"]["width"] for s in sizes
    )


def test_the_rest_of_the_graph_is_the_approved_one(tmp_path: Path) -> None:
    graph = _compiled(tmp_path)
    base = _spec("1.0.0").backend_defaults["prompt_template"]
    for node_id in ("1", "2", "3", "4", "7", "8", "9", "10", "11", "12", "15"):
        assert graph[node_id]["class_type"] == base[node_id]["class_type"]
    for node_id in ("13", "14"):
        for key, value in base[node_id]["inputs"].items():
            if key != "model":
                assert graph[node_id]["inputs"][key] == value or isinstance(value, str)
    assert graph["13"]["inputs"]["steps"] == graph["14"]["inputs"]["steps"] == 4


def test_the_clock_controls_are_whole_numbers_in_their_ranges(tmp_path: Path) -> None:
    spec = _spec()
    (tmp_path / "v.mp4").write_bytes(b"v")
    files = {"ttm_video": str(tmp_path / "v.mp4"), "ttm_mask": str(tmp_path / "v.mp4")}
    by_name = {c["name"]: c for c in operator_controls(spec)}
    assert (by_name["ttm_weak_milli"]["default"], by_name["ttm_strong_milli"]["default"]) == (
        990,
        900,
    )
    for controls in (
        {"ttm_weak_milli": 1010},
        {"ttm_strong_milli": -10},
        {"ttm_weak_milli": 995.5},
    ):
        with pytest.raises(ValueError):
            resolve_operator_controls(spec, {"operator_controls": {**files, **controls}})
    assert (
        resolve_operator_controls(spec, {"operator_controls": {**files, "ttm_strong_milli": 0}})[
            "ttm_strong_milli"
        ]
        == 0
    )


# --- VIDEO-10A-FORMS: the two form fields and their SHA-256 --------------------------------------------------------


def test_the_form_offers_the_drag_video_and_mask_as_required_file_controls() -> None:
    from src.video.workflow_controls import operator_controls

    files = [c for c in operator_controls(_spec()) if c.get("file")]
    assert [(c["name"], c["required"]) for c in files] == [("ttm_video", True), ("ttm_mask", True)]


def test_admission_freezes_each_video_with_its_sha256_and_needs_both(tmp_path: Path) -> None:
    import hashlib

    spec = _spec()
    (tmp_path / "d.mp4").write_bytes(b"drag")
    (tmp_path / "m.mp4").write_bytes(b"mask")
    frozen = resolve_operator_controls(
        spec,
        {
            "operator_controls": {
                "ttm_video": str(tmp_path / "d.mp4"),
                "ttm_mask": str(tmp_path / "m.mp4"),
            }
        },
    )
    assert frozen["ttm_video_sha256"] == hashlib.sha256(b"drag").hexdigest()
    assert frozen["ttm_mask_sha256"] == hashlib.sha256(b"mask").hexdigest()
    # a replay hands the frozen block back: the hash is taken again, never trusted
    (tmp_path / "d.mp4").write_bytes(b"changed")
    again = resolve_operator_controls(
        spec, {"operator_controls": {**frozen, "ttm_video_sha256": "x"}}
    )
    assert again["ttm_video_sha256"] == hashlib.sha256(b"changed").hexdigest()
    with pytest.raises(ValueError, match="needs a"):
        resolve_operator_controls(
            spec, {"operator_controls": {"ttm_video": str(tmp_path / "d.mp4")}}
        )
    with pytest.raises(ValueError, match="not found"):
        resolve_operator_controls(
            spec,
            {
                "operator_controls": {
                    "ttm_video": str(tmp_path / "no.mp4"),
                    "ttm_mask": str(tmp_path / "m.mp4"),
                }
            },
        )


def test_the_frozen_hashes_become_upload_checks(tmp_path: Path) -> None:
    from src.video.workflow_controls import uploaded_file_hashes

    frozen = {
        "ttm_video": "a.mp4",
        "ttm_video_sha256": "h1",
        "ttm_mask": "b.mp4",
        "ttm_mask_sha256": "h2",
        "ttm_weak_milli": 990,
    }
    assert uploaded_file_hashes(frozen) == {"a.mp4": "h1", "b.mp4": "h2"}
    assert uploaded_file_hashes(None) == {}


def test_dispatch_refuses_a_drag_video_changed_since_admission(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from src.video.workflow_input_integrity import verify_exact_dispatch_inputs

    spec = _spec()
    (tmp_path / "d.mp4").write_bytes(b"drag")
    (tmp_path / "m.mp4").write_bytes(b"mask")
    frozen = resolve_operator_controls(
        spec,
        {
            "operator_controls": {
                "ttm_video": str(tmp_path / "d.mp4"),
                "ttm_mask": str(tmp_path / "m.mp4"),
            }
        },
    )
    request = SimpleNamespace(stage_config={"operator_controls": frozen})
    verify_exact_dispatch_inputs(spec, request)
    (tmp_path / "m.mp4").write_bytes(b"other")
    with pytest.raises(ValueError, match="changed or is missing"):
        verify_exact_dispatch_inputs(spec, request)
