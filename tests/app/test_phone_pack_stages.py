"""PHONE-PACK-STAGES: the phone's run sheet names every stage a pack run will run."""

from __future__ import annotations

from types import SimpleNamespace

from src.app.phone_control.pack_stages import stages_line
from tests.app.test_phone_control_packs import compiled, site  # noqa: F401 - the fixture and helper
from tests.controller.test_site_phone_admission import native  # noqa: F401 - the fixture


def job(stages, **config):
    return SimpleNamespace(stage_chain_labels=list(stages), config=config)


def stages_of(action) -> str:
    [line] = [line for line in action.lines if "Stages: " in line]
    return line.split("Stages: ", 1)[1]


def test_passes_inside_txt2img_are_named_after_the_picture():
    record = job(
        ["txt2img", "adetailer", "upscale"],
        enable_hr=True,
        use_refiner=True,
        refiner_checkpoint="refiner.safetensors",
    )

    assert stages_line([record]) == "Stages: Picture → Refiner → Hires fix → ADetailer → Upscale."


def test_a_refiner_without_a_checkpoint_and_an_off_hires_fix_are_not_named():
    record = job(["txt2img"], enable_hr=False, use_refiner=True, refiner_checkpoint="None")

    assert stages_line([record]) == "Stages: Picture."


def test_rows_that_differ_are_each_listed_once():
    plain, fixed = job(["txt2img"]), job(["txt2img", "adetailer"])

    assert stages_line([plain, fixed, plain]) == "Stages: Picture / Picture → ADetailer."


def test_the_sheet_names_stages_the_pc_has_switched_on_now(site):  # noqa: F811 - the fixture
    before = stages_of(compiled(site))
    flags = dict(site.app._build_stage_flags())
    site.app._build_stage_flags = lambda: {**flags, "upscale": True}

    after = compiled(site)

    assert "Upscale" not in before
    assert stages_of(after).endswith("Upscale.")
    assert "upscale" in after.records[0].stage_chain_labels
