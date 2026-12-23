"""MATRIX-M6: mask, outpaint and ControlNet cells, their inbox intents and their three checks.  Hermetic: generated
pictures and records in temporary folders; no model, no backend."""

from __future__ import annotations

import dataclasses
import io
import json
import struct
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from tools.matrix import product, readback, runner
from tools.matrix.checks import RAN_FAIL, RAN_PASS, edits, run_check
from tools.matrix.intent import (
    EDIT_FEATURES,
    EDIT_SOURCE_SIZE,
    OUTPAINT_SIDE,
    build_intents,
    edit_pictures,
)
from tools.matrix.inventory import InstalledAsset, Inventory, load_inventory
from tools.matrix.plan import build_plan
from tools.matrix.probe import MISSING, REFUSED, RUNNABLE, run_probe
from tools.matrix.spec_loader import load_spec

pytestmark = pytest.mark.tool_nightly

SHA = "b" * 40
CNET = "diffusers_xl_canny_full"


def _inventory(spec: Any, *, controlnet: bool = True) -> Inventory:
    files: set[str] = set()
    for family in spec.families["families"]:
        if family["kind"] == "image":
            files.update(f.lower() for f in product.image_product(family["source"]).required_files)
    assets = [InstalledAsset("checkpoint", "x.safetensors", "sdxl")]
    if controlnet:
        assets.append(InstalledAsset("controlnet_canny", CNET, "sdxl"))
    return Inventory(tuple(assets), frozenset(files))


@pytest.fixture(scope="module")
def spec() -> Any:
    return load_spec()


@pytest.fixture(scope="module")
def built(spec, tmp_path_factory) -> Any:
    inventory = _inventory(spec)
    results = run_probe(spec, inventory, {})
    intents = build_intents(
        spec, results, inventory, source_dir=tmp_path_factory.mktemp("matrix_src")
    )
    return results, intents


def _edits(results: Any) -> dict[str, Any]:
    return {r.cell: r for r in results if r.cell.split(".")[1] in EDIT_FEATURES}


# -- the plan ----------------------------------------------------------------------------------------------------------


def test_every_image_family_lists_the_three_cells_or_says_why_not(spec, built):
    cells = _edits(built[0])
    families = {f["id"] for f in spec.families["families"] if f["kind"] == "image"}
    assert set(cells) == {f"{family}.{feature}" for family in families for feature in EDIT_FEATURES}
    assert all(cells[f"sdxl.{feature}"].outcome == RUNNABLE for feature in EDIT_FEATURES)
    for cell, result in cells.items():
        assert result.outcome in (RUNNABLE, REFUSED), (cell, result.outcome)
        if result.outcome == REFUSED:
            assert len(result.reason) > 20, cell
    assert {c for c, r in cells.items() if c.endswith(".controlnet") and r.outcome == RUNNABLE} == {
        "sdxl.controlnet"
    }


def test_no_controlnet_model_means_missing(spec):
    cells = _edits(run_probe(spec, _inventory(spec, controlnet=False), {}))
    assert cells["sdxl.controlnet"].outcome == MISSING
    assert cells["sdxl.inpaint"].outcome == RUNNABLE


def test_the_same_plan_twice_is_the_same_bytes_in_any_folder(spec, built, tmp_path):
    results, intents = built
    again = build_intents(spec, results, _inventory(spec), source_dir=tmp_path / "elsewhere")
    first, second = (build_plan(spec, results, SHA, found) for found in (intents, again))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_the_jobs_carry_the_edit_that_was_asked_for(built):
    jobs = {i["intent"]["cell"]: i for i in built[1]}
    for feature, size in (
        ("inpaint", EDIT_SOURCE_SIZE),
        ("outpaint", EDIT_SOURCE_SIZE + 2 * OUTPAINT_SIDE),
    ):
        stage = jobs[f"sdxl.{feature}"]["job"]["config"]["img2img"]
        asked = jobs[f"sdxl.{feature}"]["intent"]["edit"]["settings"]
        assert (stage["width"], stage["height"]) == (size, size)
        assert stage["denoising_strength"] == asked["denoise"]
    (unit,) = jobs["sdxl.controlnet"]["job"]["config"]["controlnet_units"]["units"]
    assert (unit["modality"], unit["model"], unit["weight"]) == ("canny", CNET, 0.8)


def _controlnet_file(folder: Path, name: str, context: int) -> None:
    """A safetensors file whose one cross-attention tensor has the given text width (2048 is SDXL)."""

    folder.mkdir(parents=True, exist_ok=True)
    tensor = {"dtype": "F16", "shape": [1, context], "data_offsets": [0, 2 * context]}
    header = json.dumps({"a.attn2.to_k.weight": tensor}).encode()
    data = struct.pack("<Q", len(header)) + header + bytes(2 * context)
    (folder / f"{name}.safetensors").write_bytes(data)


def test_only_a_proven_sdxl_canny_model_counts_as_installed(tmp_path):
    folder = tmp_path / "ControlNet"
    _controlnet_file(folder, CNET, 768)
    assert load_inventory(controlnet_root=folder).of_kind("controlnet_canny") == []
    _controlnet_file(folder, CNET, 2048)
    _controlnet_file(folder, "diffusers_xl_depth_full", 2048)
    (found,) = load_inventory(controlnet_root=folder).of_kind("controlnet_canny")
    assert Path(found.name).stem == CNET
    assert load_inventory(controlnet_root=None).of_kind("controlnet_canny") == []


# -- the batch ---------------------------------------------------------------------------------------------------------


def _run(spec: Any, built: Any, tmp_path: Path, **options: Any) -> runner.RunReport:
    results, intents = built
    plan = build_plan(spec, results, SHA, intents)
    probes = {p["id"]: p for p in spec.probes["probes"]}
    rows = [
        row
        for row in runner.select_cells(plan, probes, "full", ["sdxl"])
        if row["feature"] in EDIT_FEATURES
    ]
    return runner.run_plan(
        run_dir=tmp_path / "run",
        plan=plan,
        probe_results=[],
        rows=rows,
        recipes={"sdxl": runner.Recipe("sdxl-base", 3)},
        inbox_root=tmp_path / "inbox",
        source_dir=tmp_path / "src",
        **options,
    )


def test_the_inbox_accepts_the_three_cells(spec, built, tmp_path):
    report = _run(spec, built, tmp_path)
    assert not report.rejected and not report.app_closed and not report.refused
    (batch,) = report.batches
    written = json.loads(Path(batch["file"]).read_text(encoding="utf-8"))["intents"]
    found = {
        cell.split(".")[1]: intent for cell, intent in zip(batch["cells"], written, strict=True)
    }
    assert set(found) == set(EDIT_FEATURES)
    assert Path(found["inpaint"]["mask"]["path"]).read_bytes() == edit_pictures()["mask"]
    assert found["outpaint"]["outpaint"]["left"] == OUTPAINT_SIDE
    assert not {"width", "height"} & (set(found["inpaint"]) | set(found["outpaint"]))
    assert found["controlnet"]["controlnet"]["model"] == CNET
    assert "source" not in found["controlnet"]


def test_a_dry_run_leaves_nothing(spec, built, tmp_path):
    report = _run(spec, built, tmp_path, dry_run=True)
    assert len(report.batches) == 1 and not report.rejected
    assert list(tmp_path.iterdir()) == []


# -- the checks: each passes on a good file and fails on a bad one -------------------------------------------------------


def _context(built: Any, feature: str) -> dict[str, Any]:
    (intent,) = [i["intent"] for i in built[1] if i["intent"]["cell"] == f"sdxl.{feature}"]
    return readback.edit_context(intent)


def _source() -> Image.Image:
    return Image.open(io.BytesIO(edit_pictures()["source"])).convert("RGB")


def _save(image: Image.Image, path: Path) -> Path:
    image.save(path)
    return path


def _repainted() -> Image.Image:
    """The source with the masked middle third repainted."""

    picture, third = _source(), EDIT_SOURCE_SIZE // 3
    ImageDraw.Draw(picture).rectangle((third, third, 2 * third - 1, 2 * third - 1), fill=(9, 99, 9))
    return picture


def test_mask_check_passes_when_only_the_mask_changed(built, tmp_path):
    context = _context(built, "inpaint")
    picture = _repainted().point(lambda value: min(255, value + edits.MASK_TOLERANCE.pixel))
    result = run_check("outside_mask_unchanged", _save(picture, tmp_path / "a.png"), {}, context)
    assert result.state == RAN_PASS, result.reason
    assert edits.MASK_TOLERANCE.note in result.reason and "provisional" in result.reason


@pytest.mark.parametrize("bad", ["outside", "nothing", "size", "drift"])
def test_mask_check_fails(built, tmp_path, bad):
    context = _context(built, "inpaint")
    picture = _repainted()
    if bad == "outside":
        ImageDraw.Draw(picture).rectangle((0, 0, 60, 60), fill=(200, 0, 0))
    elif bad == "nothing":
        picture = _source()
    elif bad == "size":
        picture = picture.resize((512, 512))
    else:  # one step over the tolerance, everywhere
        picture = picture.point(lambda value: min(255, value + edits.MASK_TOLERANCE.pixel + 1))
    result = run_check("outside_mask_unchanged", _save(picture, tmp_path / "a.png"), {}, context)
    words = {"outside": "outside the mask", "nothing": "nothing changed", "size": "the source is"}
    assert result.state == RAN_FAIL and words.get(bad, "outside the mask") in result.reason
    assert bad == "size" or edits.MASK_TOLERANCE.note in result.reason


def test_the_mask_tolerance_is_read_from_its_one_place(built, tmp_path, monkeypatch):
    context, picture = _context(built, "inpaint"), _repainted()
    path = _save(picture.point(lambda value: min(255, value + 20)), tmp_path / "a.png")
    assert run_check("outside_mask_unchanged", path, {}, context).state == RAN_FAIL
    wider = dataclasses.replace(edits.MASK_TOLERANCE, pixel=20, note="measured")
    monkeypatch.setattr(edits, "MASK_TOLERANCE", wider)
    result = run_check("outside_mask_unchanged", path, {}, context)
    assert result.state == RAN_PASS and "(measured)" in result.reason


def _outpainted() -> Image.Image:
    side = EDIT_SOURCE_SIZE + 2 * OUTPAINT_SIDE
    canvas = Image.new("RGB", (side, side), (50, 60, 70))
    canvas.paste(_source(), (OUTPAINT_SIDE, OUTPAINT_SIDE))
    return canvas


def test_outpaint_check_passes_and_fails(built, tmp_path):
    context = _context(built, "outpaint")
    good = run_check("outpaint_size", _save(_outpainted(), tmp_path / "good.png"), {}, context)
    assert good.state == RAN_PASS, good.reason
    small = _save(_outpainted().crop((0, 0, 1024, 960)), tmp_path / "small.png")
    assert "expected (1024, 1024)" in run_check("outpaint_size", small, {}, context).reason
    touched = _outpainted()
    touched.putpixel((OUTPAINT_SIDE + 5, OUTPAINT_SIDE + 5), (1, 2, 3))
    result = run_check("outpaint_size", _save(touched, tmp_path / "touched.png"), {}, context)
    assert result.state == RAN_FAIL and "not unchanged" in result.reason


def test_a_changed_generated_picture_is_never_compared(built):
    (intent,) = [i["intent"] for i in built[1] if i["intent"]["cell"] == "sdxl.inpaint"]
    stale = {**intent, "edit": {**intent["edit"], "source_sha256": "0" * 64}}
    assert "source_png" not in readback.edit_context(stale)


def _unit(context: dict[str, Any], **changes: Any) -> dict[str, Any]:
    wanted = context["controlnet"]
    return {
        "modality": wanted["modality"],
        "model": wanted["model"],
        "weight": wanted["weight"],
        "unit_model": f"{CNET} [1a2b3c4d]",
        "image_sha256_sent": wanted["map_sha256"],
        **changes,
    }


def _controlled(
    folder: Path, *, png: list[Any] | None = None, manifest: list[Any] | None = None
) -> Path:
    """A finished picture with real StableNew metadata, its units in the PNG, in the manifest beside it, or nowhere."""

    from src.utils.image_metadata import build_contract_kv, write_png_metadata

    path = _save(_source().resize((64, 64)), folder / "a.png")
    payload: dict[str, Any] = {"stage": "txt2img", "generation": {"prompt": "pears"}}
    if png is not None:
        payload["controlnet_units"] = {"contract": "controlnet.v1", "units": png}
    assert write_png_metadata(
        path, build_contract_kv(payload, job_id="j", run_id="r", stage="txt2img")
    )
    if manifest is not None:
        (folder / "manifests").mkdir()
        record = {"path": str(path), "controlnet_units": {"units": manifest}}
        (folder / "manifests" / "a.json").write_text(json.dumps(record), encoding="utf-8")
    return path


def test_controlnet_check_reads_the_picture_first(built, tmp_path):
    context = _context(built, "controlnet")
    # the manifest is wrong on purpose: with a unit in the picture it must not be looked at
    path = _controlled(tmp_path, png=[_unit(context)], manifest=[_unit(context, weight=0.1)])
    result = run_check("controlnet_recorded", path, {}, context)
    assert result.state == RAN_PASS, result.reason
    assert "read from the picture's own metadata" in result.reason
    assert "manifest" not in result.reason


def test_controlnet_check_accepts_the_manifest_and_says_so(built, tmp_path):
    context = _context(built, "controlnet")
    path = _controlled(tmp_path, manifest=[_unit(context)])
    result = run_check("controlnet_recorded", path, {}, context)
    assert result.state == RAN_PASS, result.reason
    assert "read from the manifest beside the picture" in result.reason
    assert "the picture itself names no unit" in result.reason


@pytest.mark.parametrize("where", ["png", "manifest"])
@pytest.mark.parametrize(
    ("changes", "word"),
    [
        ({"weight": 0.5}, "weight"),
        ({"model": "other"}, "model"),
        ({"modality": "depth"}, "modality"),
        ({"image_sha256_sent": "0" * 64}, "map"),
        ({"unit_model": ""}, "no model name sent"),
    ],
)
def test_controlnet_check_fails_on_another_unit(built, tmp_path, where, changes, word):
    context = _context(built, "controlnet")
    units: Any = {where: [_unit(context, **changes)]}
    result = run_check("controlnet_recorded", _controlled(tmp_path, **units), {}, context)
    assert result.state == RAN_FAIL and word in result.reason
    assert ("manifest beside" in result.reason) == (where == "manifest")


def test_controlnet_check_fails_without_exactly_one_unit(built, tmp_path):
    context = _context(built, "controlnet")
    for name, records in {
        "none": {},
        "empty": {"manifest": []},
        "two": {"png": [_unit(context)] * 2},
        "text": {"png": ["canny"]},
    }.items():
        (tmp_path / name).mkdir()
        path = _controlled(tmp_path / name, **records)
        assert run_check("controlnet_recorded", path, {}, context).state == RAN_FAIL, name


def test_controlnet_check_refuses_the_manifest_of_another_picture(built, tmp_path):
    context = _context(built, "controlnet")
    path = _controlled(tmp_path, manifest=[_unit(context)])
    record = tmp_path / "manifests" / "a.json"
    record.write_text(record.read_text(encoding="utf-8").replace("a.png", "b.png"), "utf-8")
    result = run_check("controlnet_recorded", path, {}, context)
    assert result.state == RAN_FAIL and "another picture" in result.reason
