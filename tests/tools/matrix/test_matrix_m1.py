"""MATRIX-M1: image intent compiled through the product's own builders; writer file names.  Hermetic (tmp dirs only)."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from src.app.batch_inbox.paths import resolve_source_path
from tools.matrix import intent as intent_mod
from tools.matrix import product
from tools.matrix.canonical import sha256_of
from tools.matrix.cli import main as cli_main
from tools.matrix.intent import (
    HIRES,
    IMG2IMG_DENOISE,
    LORA_WEIGHT,
    NEGATIVE_PROMPT,
    PROMPT,
    SEED,
    build_intents,
    compile_cell,
    pattern_png,
)
from tools.matrix.inventory import InstalledAsset, Inventory, default_source_dir
from tools.matrix.plan import build_plan
from tools.matrix.probe import MISSING, NEEDS_OWNER, CellResult, run_probe
from tools.matrix.spec_loader import load_spec
from tools.matrix.writer import (
    FEATURES_FILE,
    TIMINGS_FILE,
    ForeignFileError,
    write_catalogue,
)

pytestmark = pytest.mark.tool_nightly

SHA = "b" * 40
#: Cells whose exact profile (locked recipe, guidance 1) makes the product drop the negative prompt on its own.
DROPS_NEGATIVE = {
    "z_image.img2img",
    "z_image.lora",
    "z_image.adetailer",
    "z_image.upscale",
    "z_image.inpaint",
    "z_image.outpaint",
    "ideogram4.lora",
}
LORA_FAMILIES = ("sdxl", "flux", "z_image", "ideogram4", "flux2_klein", "qwen_image")


@pytest.fixture(scope="module")
def spec():
    return load_spec()


def inventory(spec, *, loras: bool = True) -> Inventory:
    files: set[str] = set()
    for family in spec.families["families"]:
        if family["kind"] == "image":
            files.update(f.lower() for f in product.image_product(family["source"]).required_files)
    assets = [
        InstalledAsset("checkpoint", "x.safetensors", "sdxl"),
        InstalledAsset("adetailer", "face_yolov8n.pt"),
        InstalledAsset("upscaler", "R-ESRGAN 4x+"),
    ]
    if loras:
        assets += [InstalledAsset("lora", f"{k}_l.safetensors", k) for k in LORA_FAMILIES]
    return Inventory(tuple(assets), frozenset(files))


@pytest.fixture(scope="module")
def built(spec, tmp_path_factory):
    inv = inventory(spec)
    results = run_probe(spec, inv, {})
    intents = build_intents(spec, results, inv, source_dir=tmp_path_factory.mktemp("src"))
    return spec, inv, results, intents


def by_cell(intents):
    return {i["intent"]["cell"]: i for i in intents}


def test_every_runnable_image_cell_is_compiled_without_refusal(built):
    _, _, results, intents = built
    runnable = {r.cell for r in results if r.outcome == "runnable" and r.family != "wan22_a14b"}
    cells = by_cell(intents)
    image_runnable = {c for c in runnable if c in cells}
    assert image_runnable and set(cells) == image_runnable
    for cell, item in cells.items():
        assert "refusal" not in item, (cell, item.get("refusal"))
        assert item["job_digest"]


def test_every_cell_carries_the_intent_asked_for(built):
    _, _, _, intents = built
    for cell, item in by_cell(intents).items():
        want, job = item["intent"], item["job"]
        stages = {s["stage"]: s for s in job["stages"]}
        assert (job["config"].get("seed") if want["mode"] == "img2img" else job["seed"]) == SEED, (
            cell
        )
        # what the product changed on its own is listed, never hidden (Z-Image img2img drops the negative prompt)
        assert (job["negative_prompt"] != want["negative_prompt"]) == (
            "negative_prompt" in item["product_changed"]
        ), cell
        assert item["product_changed"] == (["negative_prompt"] if cell in DROPS_NEGATIVE else []), (
            cell
        )
        if "negative_prompt" in item["product_changed"]:
            continue
        assert job["negative_prompt"] == want["negative_prompt"], cell
        assert (job["negative_prompt"] == "") == cell.endswith(".txt2img"), cell
        if want["mode"] == "txt2img":
            assert job["positive_prompt"].startswith(PROMPT), cell
            assert job["config"]["width"] == want["width"], cell
            assert job["config"]["height"] == want["height"], cell
            assert stages["txt2img"]["steps"] == want["steps"], cell
            assert stages["txt2img"]["sampler"] == want["sampler"], cell
        feature = cell.split(".", 1)[1]
        if feature == "lora":
            name = want["lora"]["name"].rsplit(".", 1)[0]
            assert f"<lora:{name}:{LORA_WEIGHT}>" in job["positive_prompt"], cell
        else:
            assert "<lora:" not in job["positive_prompt"], cell
        assert ("hr_scale" in job["config"]) == (feature == "hires"), cell
        assert ("adetailer" in stages) == (feature == "adetailer"), cell
        assert ("upscale" in stages) == (feature == "upscale"), cell
        # Review's mask and outpaint editors build an img2img job; no other cell but img2img itself has that stage
        assert ("img2img" in stages) == (feature in ("img2img", "inpaint", "outpaint")), cell
        assert bool(want["edit"]) == (feature in ("inpaint", "outpaint")), cell
        assert bool(want["controlnet"]) == (feature == "controlnet"), cell


def test_sdxl_hires_adetailer_upscale_img2img_details(built):
    cells = by_cell(built[3])
    hires = cells["sdxl.hires"]["job"]["config"]
    assert hires["enable_hr"] is True
    assert (hires["hr_scale"], hires["hr_upscaler"]) == (HIRES["hr_scale"], HIRES["hr_upscaler"])
    assert hires["hr_second_pass_steps"] == HIRES["hr_second_pass_steps"]
    ad = {s["stage"]: s for s in cells["sdxl.adetailer"]["job"]["stages"]}["adetailer"]
    assert ad["extra"]["adetailer_model"] == "face_yolov8n.pt"
    up = {s["stage"]: s for s in cells["sdxl.upscale"]["job"]["stages"]}["upscale"]
    assert up["extra"]["upscaler"] == "R-ESRGAN 4x+"
    assert up["extra"]["upscaling_resize"] == intent_mod.UPSCALE_FACTOR
    i2i = cells["sdxl.img2img"]["job"]
    stage = {s["stage"]: s for s in i2i["stages"]}["img2img"]
    assert stage["denoising_strength"] == IMG2IMG_DENOISE
    sha = cells["sdxl.img2img"]["intent"]["img2img"]["source_sha256"]
    assert i2i["input_images"] == [f"matrix_pattern_{sha[:12]}.png"]
    assert i2i["positive_prompt"] == PROMPT and i2i["negative_prompt"] == NEGATIVE_PROMPT


@pytest.mark.parametrize(
    "cell,family",
    [
        ("flux1.txt2img", "flux1"),
        ("z_image.img2img", "z_image"),
        ("qwen_image.negative_prompt", "qwen_image"),
    ],
)
def test_other_families_use_their_exact_profile_values(built, cell, family):
    spec = built[0]
    defaults = product.image_defaults(spec.family(family)["source"])
    item = by_cell(built[3])[cell]
    assert item["intent"]["model"] == defaults["model"] != ""
    assert (item["intent"]["width"], item["intent"]["height"]) == (
        defaults["width"],
        defaults["height"],
    )
    assert item["intent"]["steps"] == defaults["steps"]


@pytest.mark.parametrize("family", ["flux1", "z_image", "ideogram4", "flux2_klein", "qwen_image"])
def test_an_exact_family_cell_names_its_profile_and_version(built, family):
    defaults = product.image_defaults(built[0].family(family)["source"])
    assert defaults["profile"]["id"] and defaults["profile"]["version"]
    item = by_cell(built[3])[f"{family}.txt2img"]
    assert item["intent"]["profile"] == defaults["profile"]


def test_a_profile_without_a_negative_prompt_gets_no_filler_one(built):
    cells = by_cell(built[3])
    assert cells["z_image.img2img"]["intent"]["negative_prompt"] == ""
    assert cells["qwen_image.img2img"]["intent"]["negative_prompt"] == NEGATIVE_PROMPT


def test_plain_checkpoint_intents_are_the_same_as_before(spec):
    inv = inventory(spec)
    defaults = product.image_defaults(spec.family("sdxl")["source"])
    intents = [
        intent_mod.cell_intent(
            spec, CellResult(f"sdxl.{f}", "sdxl", f, "runnable", ""), inv, defaults, "fixed"
        )
        for f in ("txt2img", "img2img", "negative_prompt", "lora", "hires", "adetailer", "upscale")
    ]
    assert sha256_of(intents) == "a50303ceca930c9b07d55230b98bb979ef5ffbcf463c892598c2f29655fbd9bc"


def test_lora_cell_uses_an_installed_lora_of_the_family_else_stays_missing(spec, tmp_path):
    inv = inventory(spec, loras=False)
    results = {r.cell: r for r in run_probe(spec, inv, {})}
    assert results["sdxl.lora"].outcome == MISSING
    assert "ask Rob" in results["sdxl.lora"].reason
    assert not any(
        i["intent"]["cell"].endswith(".lora")
        for i in build_intents(spec, list(results.values()), inv, source_dir=tmp_path)
    )
    # a LoRA of another family does not count
    other = Inventory(
        inv.assets + (InstalledAsset("lora", "flux_l.safetensors", "flux"),), inv.files
    )
    assert {r.cell: r for r in run_probe(spec, other, {})}["sdxl.lora"].outcome == MISSING


def test_ltx25_stays_needs_owner_and_gets_no_image_intent(built):
    spec, _, results, _ = built
    ltx = [r for r in results if r.family == "ltx25"]
    assert ltx and all(r.outcome == NEEDS_OWNER for r in ltx)


def test_a_product_refusal_is_reported_in_its_words_and_not_worked_round(built):
    item = by_cell(built[3])["sdxl.txt2img"]
    calls = []

    def refuse(**kwargs):
        calls.append(kwargs)
        raise ValueError("The frozen Z-Image profile requires its exact selected checkpoint")

    stub = SimpleNamespace(build_txt2img_job=refuse, build_img2img_job=refuse)
    out = compile_cell(item["intent"], None, stub)
    assert (
        out["refusal"]
        == "ValueError: The frozen Z-Image profile requires its exact selected checkpoint"
    )
    assert "job" not in out and len(calls) == 1  # no second attempt


def test_digest_is_stable_and_changes_with_an_intent(spec, tmp_path, monkeypatch):
    inv = inventory(spec)
    results = run_probe(spec, inv, {})

    def digest() -> str:
        intents = build_intents(spec, results, inv, source_dir=tmp_path)
        return build_plan(spec, results, SHA, intents)["digest"]

    first = digest()
    assert digest() == first
    assert first != build_plan(spec, results, SHA)["digest"]  # M0 digest (no intents) is distinct
    monkeypatch.setattr(intent_mod, "LORA_WEIGHT", 0.5)
    assert digest() != first
    monkeypatch.setattr(intent_mod, "LORA_WEIGHT", LORA_WEIGHT)
    assert digest() == first
    monkeypatch.setattr(intent_mod, "NEGATIVE_PROMPT", "something else")
    assert digest() != first


def test_digest_does_not_depend_on_where_the_source_picture_is_written(spec, tmp_path):
    inv = inventory(spec)
    results = run_probe(spec, inv, {})
    a = build_plan(spec, results, SHA, build_intents(spec, results, inv, source_dir=tmp_path / "a"))
    b = build_plan(spec, results, SHA, build_intents(spec, results, inv, source_dir=tmp_path / "b"))
    assert a["digest"] == b["digest"]


def test_prompts_have_no_people_and_the_source_is_a_generated_pattern():
    words = set(re.findall(r"[a-z]+", (PROMPT + " " + NEGATIVE_PROMPT).lower()))
    people = {
        "person",
        "people",
        "man",
        "woman",
        "girl",
        "boy",
        "face",
        "portrait",
        "child",
        "human",
        "hands",
        "model",
    }
    assert not words & people
    png = pattern_png()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and pattern_png() == png


def test_probe_cli_writes_no_picture_and_plan_prints_digest(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli_main(["plan", "--main-sha", SHA]) == 0
    assert "digest" in capsys.readouterr().out
    assert not (tmp_path / "docs").exists()


# -- writer: file names and foreign files ------------------------------------------------------------------------------


def _results(spec):
    return run_probe(spec, Inventory(), {})


def test_matrix_files_do_not_use_the_catalogue_names():
    assert FEATURES_FILE == "matrix_features.json" and TIMINGS_FILE == "matrix_timings.json"


def test_write_refuses_a_foreign_file_and_writes_nothing(spec, tmp_path):
    results = _results(spec)
    plan = build_plan(spec, results, SHA)
    for foreign_name in (FEATURES_FILE, TIMINGS_FILE):
        out = tmp_path / foreign_name.replace(".json", "")
        out.mkdir()
        # the catalogue's own layouts: a dict with image/video, and a list
        (out / FEATURES_FILE).write_text(json.dumps({"image": [], "video": []}))
        (out / TIMINGS_FILE).write_text(json.dumps([{"a": 1}]))
        # make exactly one of them foreign, the other a valid matrix file
        good = out / (TIMINGS_FILE if foreign_name == FEATURES_FILE else FEATURES_FILE)
        good.write_text(
            json.dumps(
                {
                    "schema": "matrix.timings" if good.name == TIMINGS_FILE else "matrix.features",
                    "runs": {},
                    "cells": [],
                }
            )
        )
        before = {p.name: p.read_bytes() for p in out.iterdir()}
        with pytest.raises(ForeignFileError, match="not a matrix file"):
            write_catalogue(results, plan, out)
        assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_write_replaces_its_own_files_and_creates_missing_ones(spec, tmp_path):
    results = _results(spec)
    plan = build_plan(spec, results, SHA)
    write_catalogue(results, plan, tmp_path / "fresh")
    again = write_catalogue(results, plan, tmp_path / "fresh")
    assert [p.name for p in again] == [FEATURES_FILE, TIMINGS_FILE]
    assert json.loads(again[0].read_text())["schema"] == "matrix.features"


def test_the_default_picture_folder_is_one_the_batch_inbox_accepts(tmp_path, monkeypatch):
    settings = tmp_path / "settings"
    settings.mkdir()
    (settings / "settings.json").write_text(
        json.dumps({"output_dir": str(tmp_path / "output")}), encoding="utf-8"
    )
    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(settings))
    path, _ = intent_mod.write_source_picture(default_source_dir())
    assert path.parent == default_source_dir()
    assert resolve_source_path(str(path), [tmp_path / "output"]) == path.resolve()
