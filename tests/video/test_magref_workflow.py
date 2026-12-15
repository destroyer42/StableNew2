"""VIDEO-07A: the experimental MAGREF version and its reference-canvas composer. Offline; nothing runs."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.video.magref_reference_canvas import (
    MAX_REFERENCES,
    ReferenceCanvasError,
    plan_reference_canvas,
    render_reference_canvas,
    write_reference_canvas,
)
from src.video.video_backend_types import VideoExecutionRequest
from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_catalog_wan_magref import (
    WAN_MAGREF_ID,
    WAN_MAGREF_MODEL_FILES,
    WAN_MAGREF_UNET_SHA256,
    build_wan_magref_spec,
)
from src.video.workflow_compiler import WorkflowCompiler

_FP8_SHA256 = "b397bd455b6d1cc2c638a6d7fffb4ef51aaa0df67aada564e8a5559f6b5ae79f"


def _request(tmp_path: Path) -> VideoExecutionRequest:
    return VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config={
            "seed": 11,
            "frame_count": 81,
            "source_preparation": {"target_dimensions": {"width": 832, "height": 480}},
        },
        output_dir=tmp_path,
        input_image_path=tmp_path / "canvas.png",
        prompt="two friends laugh",
        negative_prompt="blurry",
        job_id="job-7",
        workflow_inputs={},
    )


# ---- workflow version -------------------------------------------------------------------------------------------


def test_fp8_weights_are_pinned_by_full_sha256_and_nothing_else_is_new() -> None:
    files = {entry[0]: entry for entry in WAN_MAGREF_MODEL_FILES}
    assert WAN_MAGREF_UNET_SHA256 == _FP8_SHA256
    assert files["wan_magref_unet"][1] == "Wan2_1-Wan-I2V-MAGREF-14B_fp8_e4m3fn.safetensors"
    assert files["wan_magref_unet"][3] == _FP8_SHA256
    assert all(len(entry[3]) == 64 and int(entry[3], 16) >= 0 for entry in WAN_MAGREF_MODEL_FILES)
    assert len({entry[3] for entry in WAN_MAGREF_MODEL_FILES}) == len(WAN_MAGREF_MODEL_FILES)


def test_graph_is_the_standard_i2v_path_on_stock_nodes() -> None:
    spec = build_wan_magref_spec()
    graph = spec.backend_defaults["prompt_template"]
    kinds = [node["class_type"] for node in graph.values()]
    for kind in (
        "UNETLoader",
        "WanImageToVideo",
        "KSampler",
        "LoadImage",
        "VAEDecode",
        "SaveImage",
    ):
        assert kinds.count(kind) == 1
    declared = {d.locator for d in spec.dependency_specs if d.dependency_kind == "stock_node"}
    assert declared == set(kinds)
    assert not [d for d in spec.dependency_specs if d.dependency_kind == "owned_node"]
    assert next(n for n in graph.values() if n["class_type"] == "UNETLoader")["inputs"][
        "weight_dtype"
    ] == ("fp8_e4m3fn")


def test_it_is_experimental_opt_in_and_never_a_default() -> None:
    spec = build_wan_magref_spec()
    assert (spec.workflow_id, spec.workflow_version) == (WAN_MAGREF_ID, "1.0.0")
    assert spec.governance_state == "experimental"
    assert spec.backend_defaults["picker_default"] is False
    assert spec.backend_defaults["make_video_default"] is False
    assert spec.backend_defaults["operator_projection"]["not_task_default"] is True
    assert "NOT QUALIFIED" in spec.backend_defaults["provenance"]["qualification"]
    assert "resource_readiness" not in spec.backend_defaults


def test_compile_fills_the_graph(tmp_path: Path) -> None:
    compiled = WorkflowCompiler().compile(build_wan_magref_spec(), _request(tmp_path))
    prompt = compiled.backend_payload["prompt"]
    by_kind = {node["class_type"]: node["inputs"] for node in prompt.values()}
    assert by_kind["WanImageToVideo"]["width"] == 832
    assert by_kind["WanImageToVideo"]["length"] == 81
    assert by_kind["KSampler"]["seed"] == 11
    assert by_kind["SaveImage"]["filename_prefix"] == "stablenew/wan_magref_job-7"


def test_registered_once_and_not_a_task_default() -> None:
    specs = [s for s in build_builtin_workflow_specs() if s.workflow_id == WAN_MAGREF_ID]
    assert [s.to_dict() for s in specs] == [build_wan_magref_spec().to_dict()]


# ---- reference canvas composer ----------------------------------------------------------------------------------


def _inside(layout, placement) -> bool:
    return (
        placement.x >= 0
        and placement.y >= 0
        and placement.x + placement.width <= layout.canvas_width
        and placement.y + placement.height <= layout.canvas_height
    )


def _overlap(a, b) -> bool:
    return not (
        a.x + a.width <= b.x
        or b.x + b.width <= a.x
        or a.y + a.height <= b.y
        or b.y + b.height <= a.y
    )


@pytest.mark.parametrize("canvas", [(832, 480), (480, 832), (640, 640)])
@pytest.mark.parametrize("count", [1, 2, 3, 4])
def test_references_fit_the_canvas_and_never_overlap(canvas: tuple[int, int], count: int) -> None:
    sizes = [(1024, 1024), (600, 900), (1920, 1080), (300, 300)][:count]
    layout = plan_reference_canvas(canvas, sizes)
    assert len(layout.placements) == count
    assert all(_inside(layout, p) for p in layout.placements)
    for i, first in enumerate(layout.placements):
        for second in layout.placements[i + 1 :]:
            assert not _overlap(first, second)


def test_aspect_ratio_is_kept_and_a_single_reference_fills_the_canvas() -> None:
    layout = plan_reference_canvas((832, 480), [(1000, 1000)])
    only = layout.placements[0]
    assert only.width == only.height  # square stays square
    assert only.height >= 480 * 0.9
    assert only.x == (832 - only.width) // 2


def test_two_references_sit_side_by_side_on_landscape_and_stacked_on_portrait() -> None:
    wide = plan_reference_canvas((832, 480), [(500, 500), (500, 500)]).placements
    assert wide[0].x < wide[1].x and abs(wide[0].y - wide[1].y) <= 1
    tall = plan_reference_canvas((480, 832), [(500, 500), (500, 500)]).placements
    assert tall[0].y < tall[1].y and abs(tall[0].x - tall[1].x) <= 1


def test_three_references_centre_the_last_one() -> None:
    placements = plan_reference_canvas((832, 480), [(400, 400)] * 3).placements
    last = placements[2]
    assert abs((last.x + last.width / 2) - 832 / 2) <= 1
    assert last.y > placements[0].y


@pytest.mark.parametrize("sizes", [[], [(10, 10)] * (MAX_REFERENCES + 1), [(0, 10)]])
def test_bad_reference_lists_are_refused(sizes) -> None:
    with pytest.raises(ReferenceCanvasError):
        plan_reference_canvas((832, 480), sizes)


def test_tiny_canvas_is_refused() -> None:
    with pytest.raises(ReferenceCanvasError):
        plan_reference_canvas((32, 480), [(10, 10)])


def test_layout_record_is_plain_data() -> None:
    record = plan_reference_canvas((832, 480), [(400, 300)]).as_record()
    assert record["canvas"] == {"width": 832, "height": 480}
    assert set(record["references"][0]) == {"index", "x", "y", "width", "height"}


def test_render_pastes_references_and_marks_them_in_the_mask() -> None:
    pil = pytest.importorskip("PIL.Image")
    red = pil.new("RGB", (200, 100), (255, 0, 0))
    blue = pil.new("RGB", (100, 200), (0, 0, 255))
    layout = plan_reference_canvas((832, 480), [(200, 100), (100, 200)])
    canvas, mask = render_reference_canvas(layout, [red, blue])
    assert canvas.size == mask.size == (832, 480)
    first, second = layout.placements
    assert canvas.getpixel((first.x + first.width // 2, first.y + first.height // 2)) == (255, 0, 0)
    assert canvas.getpixel((second.x + second.width // 2, second.y + second.height // 2)) == (
        0,
        0,
        255,
    )
    assert canvas.getpixel((0, 0)) == (127, 127, 127)
    assert mask.getpixel((first.x + 1, first.y + 1)) == 255
    assert mask.getpixel((0, 0)) == 0
    with pytest.raises(ReferenceCanvasError):
        render_reference_canvas(layout, [red])


def test_write_puts_canvas_and_mask_png_in_the_folder(tmp_path: Path) -> None:
    pil = pytest.importorskip("PIL.Image")
    layout = plan_reference_canvas((480, 832), [(64, 64)])
    paths = write_reference_canvas(layout, [pil.new("RGB", (64, 64), (9, 9, 9))], tmp_path / "out")
    assert paths["canvas"].name == "magref_canvas.png" and paths["canvas"].is_file()
    assert paths["mask"].name == "magref_canvas_mask.png" and paths["mask"].is_file()
