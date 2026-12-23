"""MODEL-FIX: the smoke plan gives each installed family the recipe it needs (offline; no GPU, no Forge, no model read).

The 2026-12-05 smoke blocked the FLUX.1 files ("no recipe for this file layout") because a CLI process has no registry
snapshot to recognise them, and ran the Klein 9B and Z-Image derivatives on the 4-step distilled recipe or no sampler.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.assets.flux_variant import VARIANT_FLUX1_DEV, VARIANT_FLUX1_SCHNELL, VARIANT_FLUX2_KLEIN_9B
from src.image_backends import forge_flux1_profile
from tools.acceptance import image_model_smoke as smoke

pytestmark = pytest.mark.tool_nightly

DEV_ROW = {
    "name": "flux1-dev-Q4_K_S",
    "file": "flux1-dev-Q4_K_S.gguf",
    "family": None,
    "architecture": "flux_dit",
    "role": "transformer",
    "variant": (VARIANT_FLUX1_DEV, False),
}
SCHNELL_ROW = {
    **DEV_ROW,
    "name": "flux1-schnell-Q5_K_S",
    "file": "flux1-schnell-Q5_K_S.gguf",
    "variant": (VARIANT_FLUX1_SCHNELL, False),
}
KLEIN_9B_ROW = {
    "name": "flux-2-klein-base-9b-Q6_K",
    "file": "flux-2-klein-base-9b-Q6_K.gguf",
    "family": None,
    "architecture": "flux2_dit",
    "role": "transformer",
    "variant": (VARIANT_FLUX2_KLEIN_9B, False),
}
KLEIN_4B_LIKE_ROW = {**KLEIN_9B_ROW, "name": "klein-4b-merge", "variant": ("flux2_klein_4b", False)}
JUGGERNAUT_Z_ROW = {
    "name": "juggernautZ_v10FastBy_pruned_fp8",
    "file": "juggernautZ_v10FastBy_pruned_fp8.safetensors",
    "family": None,
    "architecture": "z_image_dit",
    "role": "transformer",
}
F3_ROW = {
    "name": "flux3Klein_klein_pruned_int8",
    "file": "flux3Klein_klein_pruned_int8.safetensors",
    "family": None,
    "architecture": "unrecognized_dit",
    "role": "transformer",
    "declared": "f3-image-small",
}
MYSTERY_ROW = {
    "name": "mystery",
    "file": "mystery.safetensors",
    "family": None,
    "architecture": "something_new",
}


def _job(row: dict[str, Any]) -> smoke.ModelJob:
    (job,) = smoke.build_plan([row])
    return job


def test_a_flux1_file_runs_under_the_family_profile_its_own_header_selects() -> None:
    dev, schnell = _job(DEV_ROW), _job(SCHNELL_ROW)

    assert (
        dev.runnable
        and dev.profile == "flux1_dev_gguf v3"
        and (dev.width, dev.height, dev.steps) == (1024, 1024, 20)
    )
    assert schnell.runnable and schnell.profile == "flux1_schnell v3" and schnell.steps == 4
    assert dev.family == schnell.family == "flux1" and dev.backend == "forge_webui"


def test_the_installed_variant_lookup_stamps_the_profile_on_the_frozen_job(tmp_path: Path) -> None:
    previous = forge_flux1_profile.install_variant_lookup(None)
    try:
        smoke.install_picker_variants([DEV_ROW, SCHNELL_ROW, KLEIN_9B_ROW])
        njr = smoke.freeze_njr(_job(DEV_ROW), tmp_path)
        schnell = smoke.freeze_njr(_job(SCHNELL_ROW), tmp_path)
    finally:
        forge_flux1_profile.install_variant_lookup(previous)

    assert njr.backend_options["image"]["model_profile"] == {"id": "flux1_dev_gguf", "version": 3}
    assert schnell.backend_options["image"]["model_profile"] == {
        "id": "flux1_schnell",
        "version": 3,
    }
    assert (njr.stages[0].sampler_name, njr.stages[0].scheduler, njr.stages[0].steps) == (
        "Euler",
        "Simple",
        20,
    )


def test_the_picker_variants_fall_back_to_the_previously_installed_lookup() -> None:
    previous = forge_flux1_profile.install_variant_lookup(
        lambda name: ("flux1_dev", False) if name == "old" else None
    )
    try:
        smoke.install_picker_variants([SCHNELL_ROW])
        assert forge_flux1_profile.variant_for_model("old") == ("flux1_dev", False)
        assert forge_flux1_profile.variant_for_model("flux1-schnell-Q5_K_S") == (
            VARIANT_FLUX1_SCHNELL,
            False,
        )
        assert forge_flux1_profile.variant_for_model("unlisted") is None
    finally:
        forge_flux1_profile.install_variant_lookup(previous)


def test_klein_base_9b_gets_the_undistilled_recipe_not_the_4b_one() -> None:
    nine, other = _job(KLEIN_9B_ROW), _job(KLEIN_4B_LIKE_ROW)

    assert nine.family == "flux2_klein_base" and (nine.steps, nine.cfg_scale) == (20, 4.0)
    assert (nine.sampler, nine.scheduler) == ("Euler", "Beta")
    assert other.family == "flux2_klein" and other.steps == 4 and other.sampler == ""


def test_a_z_image_derivative_gets_the_turbo_recipe() -> None:
    job = _job(JUGGERNAUT_Z_ROW)

    assert (job.steps, job.cfg_scale, job.sampler, job.scheduler, job.clip_skip) == (
        9,
        1.0,
        "Euler",
        "Beta",
        1,
    )


def test_a_layout_no_pinned_runtime_contains_is_said_to_be_unsupported_not_missing_a_recipe() -> (
    None
):
    f3, mystery = _job(F3_ROW), _job(MYSTERY_ROW)

    assert not f3.runnable and "unsupported layout" in f3.blocked and "f3-image-small" in f3.blocked
    assert not mystery.runnable and mystery.blocked.startswith("no recipe for this file layout")


@pytest.mark.parametrize("row", [KLEIN_9B_ROW, JUGGERNAUT_Z_ROW])
def test_the_recipes_freeze_into_a_job_with_their_sampler(
    row: dict[str, Any], tmp_path: Path
) -> None:
    job = _job(row)
    njr = smoke.freeze_njr(job, tmp_path)

    stage = njr.stages[0]
    assert (stage.sampler_name, stage.scheduler, stage.steps, stage.cfg_scale) == (
        job.sampler,
        job.scheduler,
        job.steps,
        job.cfg_scale,
    )


def test_the_picker_rows_carry_the_layout_class_and_declared_architecture_keys(
    tmp_path: Path,
) -> None:
    import json
    import struct

    from tools.diagnostics.model_file_audit import checkpoint_pickers

    folder = tmp_path / "models" / "Stable-diffusion"
    folder.mkdir(parents=True)
    header = json.dumps({"w": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}}).encode()
    (folder / "plain.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + bytes(2))

    (row,) = checkpoint_pickers(tmp_path)

    assert row["name"] == "plain" and row["variant"] is None and row["declared"] == ""


def test_the_picker_variants_match_a_job_that_names_the_file_with_its_extension() -> None:
    """IMG-BAKEOFF names FLUX.1 files ``x.gguf``; the picker lists the stem. Both must select the family profile."""

    previous = forge_flux1_profile.install_variant_lookup(None)
    try:
        smoke.install_picker_variants([DEV_ROW, SCHNELL_ROW])
        assert forge_flux1_profile.variant_for_model("flux1-dev-Q4_K_S.gguf") == (
            "flux1_dev",
            False,
        )
        assert forge_flux1_profile.variant_for_model("flux1-schnell-Q5_K_S.gguf [abc123]") == (
            "flux1_schnell",
            False,
        )
        assert forge_flux1_profile.variant_for_model("flux1-dev-Q4_K_S.safetensors") == (
            "flux1_dev",
            False,
        )
        assert forge_flux1_profile.variant_for_model("other.gguf") is None
    finally:
        forge_flux1_profile.install_variant_lookup(previous)
