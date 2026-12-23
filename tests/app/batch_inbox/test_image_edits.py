"""MATRIX-M6 inbox: the mask, outpaint and controlnet blocks of an ``image_recipe`` intent."""

from __future__ import annotations

import inspect
import json
import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image, ImageDraw

from src.app.batch_inbox import BatchRejected, RejectReason, parse_batch_bytes
from src.app.batch_inbox import schema as s
from src.app.batch_inbox.planning import ImageRecipePlanner
from src.app.batch_inbox.service import is_reprocess
from src.conditioning import openpose_snapshot
from src.controller.masked_edit_service import MaskEditSettings
from src.controller.outpaint_edit_service import OutpaintSettings
from src.pipeline import image_edit_inputs, openpose_compile

MODEL = "juggernautXL_v9.safetensors"
CNET = "diffusers_xl_canny_full"


@pytest.fixture(autouse=True)
def snapshots(monkeypatch, tmp_path) -> Path:
    state = tmp_path / "state"
    monkeypatch.setattr(
        image_edit_inputs, "default_snapshot_root", lambda: state / "image_edit_inputs"
    )
    for module in (openpose_compile, openpose_snapshot):
        monkeypatch.setattr(module, "default_snapshot_root", lambda: state / "openpose")
    return state


def picture(path: Path, size: tuple[int, int] = (256, 256), mode: str = "RGB") -> str:
    image = Image.new(mode, size, 0 if mode == "L" else (40, 90, 140))
    if mode == "L":
        ImageDraw.Draw(image).rectangle((64, 64, 127, 127), fill=255)
    image.save(path)
    return str(path)


def weights(folder: Path, name: str, context: int) -> None:
    """A safetensors file with one cross-attention tensor of the given text-context width."""

    folder.mkdir(parents=True, exist_ok=True)
    size = 2 * context
    tensor = {"dtype": "F16", "shape": [1, context], "data_offsets": [0, size]}
    header = json.dumps({"a.attn2.to_k.weight": tensor}).encode()
    data = struct.pack("<Q", len(header)) + header + bytes(size)
    (folder / f"{name}.safetensors").write_bytes(data)


def planner(tmp_path: Path, folder: Path | None = None) -> ImageRecipePlanner:
    profile: Any = SimpleNamespace(
        model=SimpleNamespace(kind="model", display_name=MODEL, key="sdxl:juggernaut"),
        settings={"steps": 20, "width": 832, "height": 1216, "sampler_name": "DPM++ 2M"},
        phone_values={},
    )
    return ImageRecipePlanner(
        lambda recipe, revision: profile,
        lambda: [MODEL],
        output_dir=lambda: str(tmp_path / "out"),
        controlnet_folder=lambda: folder,
    )


def parse(inbox: Any, **intent: Any) -> Any:
    batch = inbox.batch(intents=[inbox.recipe(**intent)])
    return parse_batch_bytes(inbox.encode(batch), source_roots=[inbox.root])


def plan(inbox: Any, tmp_path: Path, folder: Path | None = None, **intent: Any) -> Any:
    batch = parse(inbox, **intent)
    (record,) = planner(tmp_path, folder).plan(batch, 0, batch.intents[0])
    return record


def refused(inbox: Any, **intent: Any) -> RejectReason:
    with pytest.raises(BatchRejected) as caught:
        parse(inbox, **intent)
    return caught.value.reason


def unit(inbox: Any, **changes: Any) -> dict[str, Any]:
    return {
        "modality": "canny",
        "model": CNET,
        "map": picture(inbox.root / "map.png", (512, 512)),
        **changes,
    }


# -- shape and limits ------------------------------------------------------------------------------------------------


def test_the_inbox_limits_are_the_editors_limits() -> None:
    masks = inspect.signature(MaskEditSettings).parameters
    canvas = inspect.signature(OutpaintSettings).parameters
    mask, outpaint = s.MaskEdit("m"), s.OutpaintEdit(left=8)
    assert (mask.denoise, mask.blur, mask.padding) == tuple(
        masks[name].default for name in ("denoise", "mask_blur", "padding")
    )
    assert (outpaint.denoise, outpaint.blur) == tuple(
        canvas[name].default for name in ("denoise", "mask_blur")
    )
    MaskEditSettings(
        "p", denoise=s.MAX_DENOISE, mask_blur=s.MAX_MASK_BLUR, padding=s.MAX_MASK_PADDING
    ).validate()
    MaskEditSettings("p", denoise=s.MIN_DENOISE, mask_blur=0, padding=0).validate()
    for bad in ({"mask_blur": s.MAX_MASK_BLUR + 1}, {"padding": s.MAX_MASK_PADDING + 1}):
        with pytest.raises(ValueError):
            MaskEditSettings("p", **bad).validate()


@pytest.mark.parametrize(
    "block", [{"denoise": 0}, {"denoise": 1.1}, {"blur": 65}, {"padding": 257}, {"extra": 1}]
)
def test_a_mask_block_out_of_bounds_is_refused(inbox, block) -> None:
    path = str(inbox.source)
    assert refused(inbox, source=path, mask={"path": path, **block}) in (
        RejectReason.FIELD_INVALID,
        RejectReason.UNKNOWN_KEY,
    )


@pytest.mark.parametrize(
    "block", [{}, {"left": 0}, {"left": 12}, {"left": 2056}, {"left": -8}, {"left": 8, "blur": 65}]
)
def test_an_outpaint_block_out_of_bounds_is_refused(inbox, block) -> None:
    assert refused(inbox, source=str(inbox.source), outpaint=block) is RejectReason.FIELD_INVALID


@pytest.mark.parametrize(
    "change",
    [
        {"modality": "tile"},
        {"model": "folder/unit"},
        {"model": "folder\\unit"},
        {"weight": -0.05},
        {"weight": 2.5},
        {"guidance_start": 0.8, "guidance_end": 0.5},
    ],
)
def test_a_controlnet_block_out_of_bounds_is_refused(inbox, change) -> None:
    assert refused(inbox, controlnet=unit(inbox, **change)) is RejectReason.FIELD_INVALID


def test_blocks_that_cannot_go_together_are_refused(inbox) -> None:
    source = str(inbox.source)
    mask, sides = {"path": source}, {"left": 64}
    assert refused(inbox, mask=mask) is RejectReason.FIELD_MISSING
    assert refused(inbox, outpaint=sides) is RejectReason.FIELD_MISSING
    for intent in (
        {"source": source, "mask": mask, "outpaint": sides},
        {"source": source, "controlnet": unit(inbox)},
        {"source": source, "mask": mask, "width": 512, "height": 512},
        {"source": source, "outpaint": sides, "width": 512, "height": 512},
    ):
        assert refused(inbox, **intent) is RejectReason.FIELD_INVALID


def test_a_mask_or_map_outside_the_allowed_folders_is_refused(inbox) -> None:
    outside = str(inbox.outside)
    reason = refused(inbox, source=outside)
    assert refused(inbox, source=str(inbox.source), mask={"path": outside}) is reason
    assert refused(inbox, controlnet=unit(inbox, map=outside)) is reason


# -- planning --------------------------------------------------------------------------------------------------------


def test_a_mask_becomes_the_job_review_would_queue(inbox, tmp_path, snapshots) -> None:
    source = picture(inbox.root / "s.png")
    mask = picture(inbox.root / "m.png", mode="L")

    record = plan(
        inbox, tmp_path, source=source, mask={"path": mask, "denoise": 0.6, "blur": 2}, seed=7
    )

    assert is_reprocess(record)
    stage = record.config["img2img"]
    frozen = stage[image_edit_inputs.KEY]
    assert (stage["denoising_strength"], stage["width"], stage["height"]) == (0.6, 256, 256)
    assert stage["seed"] == 7 and stage["steps"] == 20
    assert Path(frozen["mask"]["path"]).parent == snapshots / "image_edit_inputs"
    assert Path(frozen["mask"]["path"]).read_bytes() == Path(mask).read_bytes()


def test_an_outpaint_job_has_the_grown_canvas(inbox, tmp_path) -> None:
    source = picture(inbox.root / "s.png")

    record = plan(inbox, tmp_path, source=source, outpaint={"left": 64, "bottom": 128})

    stage = record.config["img2img"]
    assert (stage["width"], stage["height"]) == (320, 384)


@pytest.mark.parametrize("bad", ["size", "colour", "black", "text"])
def test_a_bad_mask_is_refused(inbox, tmp_path, bad) -> None:
    source = picture(inbox.root / "s.png")
    target = inbox.root / "m.png"
    if bad == "size":
        picture(target, (128, 256), "L")
    elif bad == "colour":
        picture(target)
    elif bad == "black":
        Image.new("L", (256, 256), 0).save(target)
    else:
        target.write_bytes(b"not a picture")

    with pytest.raises(ValueError):
        plan(inbox, tmp_path, source=source, mask={"path": str(target)})


def test_a_controlnet_job_records_the_unit(inbox, tmp_path, snapshots) -> None:
    folder = tmp_path / "ControlNet"
    weights(folder, CNET, 2048)

    record = plan(inbox, tmp_path, folder, controlnet=unit(inbox, weight=0.8))

    (frozen,) = record.config["controlnet_units"]["units"]
    assert (frozen["modality"], frozen["model"], frozen["weight"]) == ("canny", CNET, 0.8)
    assert "controlnet_units" in record.provenance.metadata["conditioning"]
    assert Path(frozen["snapshot"]["path"]).parent == snapshots / "openpose"


def test_a_missing_or_wrong_family_controlnet_is_refused(inbox, tmp_path) -> None:
    folder = tmp_path / "ControlNet"
    for absent in (None, folder):
        with pytest.raises(BatchRejected) as caught:
            plan(inbox, tmp_path, absent, controlnet=unit(inbox))
        assert caught.value.reason is RejectReason.MODEL_MISSING
    weights(folder, CNET, 2048)
    with pytest.raises(ValueError, match="cannot admit depth"):
        plan(inbox, tmp_path, folder, controlnet=unit(inbox, modality="depth"))
    weights(folder, CNET, 768)
    with pytest.raises(ValueError, match="not an SDXL ControlNet"):
        plan(inbox, tmp_path, folder, controlnet=unit(inbox))
    (folder / f"{CNET}.safetensors").write_bytes(b"junk")
    with pytest.raises(ValueError, match="not an SDXL ControlNet"):
        plan(inbox, tmp_path, folder, controlnet=unit(inbox))
