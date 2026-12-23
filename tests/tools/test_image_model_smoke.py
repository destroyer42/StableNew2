"""MODEL-AUDIT: the every-model image smoke harness (``tools/acceptance/image_model_smoke.py``), offline.

No GPU, no backend and no queue: the plan, the filters, the dry-run text, the stop rules and the NJR each job freezes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tools.acceptance import image_model_smoke as smoke

pytestmark = pytest.mark.tool_nightly

SDXL_ROW = {
    "name": "realvisxl",
    "file": "realvisxl.safetensors",
    "family": "sdxl",
    "architecture": "sdxl_unet_bundle",
}
SD1_ROW = {
    "name": "dreamshaper_8",
    "file": "dreamshaper_8.safetensors",
    "family": "sd1",
    "architecture": "sd1",
}
ZIMAGE_ROW = {
    "name": "zImageTurboQuantized_fp8ScaledE4m3fnKJ",
    "file": "zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors",
    "family": None,
    "architecture": "z_image_dit",
}
BLOCKED_ROW = {
    "name": "needs_a_file",
    "file": "needs_a_file.safetensors",
    "family": None,
    "architecture": "qwen_image_dit",
    "block": "ComfyUI needs one unambiguous 'needs_a_file' in models/diffusion_models.",
}
UNKNOWN_ROW = {
    "name": "mystery",
    "file": "mystery.safetensors",
    "family": None,
    "architecture": "unrecognized_dit",
}
EXCLUDED_ROW = {"name": "sidecar", "file": "sidecar.safetensors", "family": None, "excluded": True}


def _plan(rows: list[dict[str, Any]] | None = None, **kwargs: Any) -> list[smoke.ModelJob]:
    return smoke.build_plan(rows if rows is not None else [SDXL_ROW, SD1_ROW, ZIMAGE_ROW], **kwargs)


def test_every_listed_model_gets_one_job_at_its_own_default_recipe() -> None:
    plan = {job.label: job for job in _plan()}
    sdxl, sd1, zimage = (
        plan["realvisxl"],
        plan["dreamshaper-8"],
        plan["zimageturboquantized-fp8scaledE4m3fnkj".lower()],
    )
    assert (sdxl.width, sdxl.height, sdxl.steps, sdxl.family) == (1024, 1024, 20, "sdxl")
    assert (sdxl.sampler, sdxl.scheduler, sdxl.clip_skip) == ("Euler a", "Karras", 2)
    assert (sd1.width, sd1.height, sd1.family) == (512, 512, "sd1")
    # A profile owns its recipe: its default (first) size and steps, no sampler fields of the harness.
    assert (zimage.width, zimage.height, zimage.steps, zimage.sampler) == (1024, 1024, 9, "")
    assert zimage.profile.startswith("z_image_turbo_fp8_scaled v")
    assert all(job.backend == "forge_webui" for job in plan.values())


def test_a_picker_block_or_missing_recipe_is_listed_but_not_dispatched_by_default() -> None:
    plan = _plan([SDXL_ROW, BLOCKED_ROW, UNKNOWN_ROW, EXCLUDED_ROW])
    assert {job.label for job in plan} == {"realvisxl", "needs-a-file", "mystery"}
    blocked = {job.label: job.blocked for job in plan if job.blocked}
    assert "unambiguous" in blocked["needs-a-file"] and "unsupported layout" in blocked["mystery"]

    dispatched: list[str] = []

    def execute(job: smoke.ModelJob) -> smoke.SmokeRow:
        dispatched.append(job.label)
        return smoke.SmokeRow(job, status="completed")

    rows, code = smoke.run_plan(plan, execute)
    assert dispatched == ["realvisxl"] and code == smoke.EXIT_OK
    assert {r.job.label: r.status for r in rows} == {
        "realvisxl": "completed",
        "needs-a-file": "blocked",
        "mystery": "blocked",
    }
    again: list[str] = []
    smoke.run_plan(
        plan,
        lambda j: (again.append(j.label), smoke.SmokeRow(j, status="failed"))[1],
        include_blocked=True,
    )
    assert set(again) == {"realvisxl", "needs-a-file", "mystery"}


def test_a_checkpoint_the_picker_hides_by_default_is_planned_blocked_with_its_reason() -> None:
    hidden = {
        **SDXL_ROW,
        "name": "old",
        "file": "old.safetensors",
        "hidden": "in a Not Working folder",
    }
    (job,) = _plan([hidden])
    assert not job.runnable and "in a Not Working folder" in job.blocked


def test_own_backend_models_are_planned_and_ordered_before_forge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST as ideogram

    plan = _plan(offers=[(ideogram.display_name, ideogram.model_name)])
    first = plan[0]
    assert first.backend == "diffusers" and first.family == "ideogram"
    assert first.profile == f"{ideogram.profile_id} v{ideogram.version}"
    assert (first.width, first.height) == ideogram.geometries[0]
    assert [job.backend for job in plan] == [
        "diffusers",
        "forge_webui",
        "forge_webui",
        "forge_webui",
    ]


def test_a_model_the_list_does_not_offer_is_planned_as_blocked_with_the_reason() -> None:
    plan = _plan(
        [SDXL_ROW],
        unoffered={
            "ideogram-4-nf4-diffusers@1874bc70": (
                "Ideogram 4 NF4 (Diffusers)",
                "bitsandbytes is not installed",
            )
        },
    )
    (ideogram,) = [job for job in plan if job.family == "ideogram"]
    assert ideogram.blocked == "not offered in the model list: bitsandbytes is not installed"


def test_only_and_skip_filter_by_substring_and_compose() -> None:
    plan = _plan()
    assert [j.label for j in smoke.select(plan, only=["z-image,zimage"])] == [
        "zimageturboquantized-fp8scaled" + "e4m3fnkj"
    ]
    assert {j.family for j in smoke.select(plan, skip=["sd1", "sdxl"])} == {"z_image"}
    assert smoke.select(plan, only=["sdxl"], skip=["realvis"]) == []
    assert len(smoke.select(plan)) == 3


def test_the_dry_run_counts_the_models_and_estimates_the_time() -> None:
    plan = _plan([SDXL_ROW, SD1_ROW, BLOCKED_ROW])
    text = smoke.dry_run_text(plan)
    assert "3 models planned, 2 would be dispatched, 1 blocked" in text
    assert "BLOCKED" in text and "0 h 01 min" in text  # 60 s + 35 s
    assert "3 would be dispatched" in smoke.dry_run_text(plan, include_blocked=True)


def test_device_loss_and_a_job_timeout_stop_the_whole_run() -> None:
    plan = _plan([SDXL_ROW, SD1_ROW, ZIMAGE_ROW])
    for status, error, code in (
        ("failed", "CUDA error: device lost", smoke.EXIT_DEVICE_LOSS),
        ("timeout", "did not reach a terminal state", smoke.EXIT_STOPPED),
    ):
        ran: list[str] = []

        def execute(
            job: smoke.ModelJob,
            status: str = status,
            error: str = error,
            ran: list[str] = ran,
        ) -> smoke.SmokeRow:
            ran.append(job.label)
            return smoke.SmokeRow(job, status=status, error=error)

        rows, got = smoke.run_plan(plan, execute)
        assert got == code and len(ran) == 1
        assert [r.status for r in rows[1:]] == ["not_dispatched"] * 2


def test_three_failures_in_a_row_skip_only_the_rest_of_that_backend() -> None:
    from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST as ideogram

    rows_in = [{**SDXL_ROW, "name": f"m{i}", "file": f"m{i}.safetensors"} for i in range(5)]
    plan = _plan(rows_in, offers=[(ideogram.display_name, ideogram.model_name)])
    ran: list[str] = []

    def execute(job: smoke.ModelJob) -> smoke.SmokeRow:
        ran.append(job.label)
        return smoke.SmokeRow(
            job, status="failed" if job.backend == "forge_webui" else "completed", error="boom"
        )

    rows, code = smoke.run_plan(plan, execute)
    assert code == smoke.EXIT_STOPPED
    assert (
        ran.count("ideogram-4-nf4-diffusers") == 1 and sum(r.status == "failed" for r in rows) == 3
    )
    assert [r.status for r in rows].count("not_dispatched") == 2


def test_a_failed_model_is_a_finding_not_a_stop() -> None:
    plan = _plan([SDXL_ROW, SD1_ROW])
    results = iter(["failed", "completed"])
    rows, code = smoke.run_plan(plan, lambda j: smoke.SmokeRow(j, status=next(results)))
    assert code == smoke.EXIT_JOB_FAILED and [r.status for r in rows] == ["failed", "completed"]


def test_the_backend_change_hook_fires_once_per_backend_in_order() -> None:
    from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST as ideogram

    plan = _plan(offers=[(ideogram.display_name, ideogram.model_name)])
    seen: list[str] = []
    smoke.run_plan(
        plan, lambda j: smoke.SmokeRow(j, status="completed"), on_backend_change=seen.append
    )
    assert seen == ["diffusers", "forge_webui"]


def test_refusals_are_the_eval_suite_rules() -> None:
    free = {"comfy_endpoint_state": "free", "a1111_endpoint_state": "free"}
    assert smoke.refusals(free, gui_running=False) == []
    assert any("StableNew app is running" in r for r in smoke.refusals(free, gui_running=True))
    assert smoke.refusals({**free, "comfy_endpoint_state": "healthy"}, gui_running=False)
    assert smoke.refusals({**free, "a1111_endpoint_state": "healthy"}, gui_running=False)


@pytest.mark.parametrize(
    ("row", "check"),
    [
        (SDXL_ROW, lambda njr: (njr.width, njr.height, njr.steps) == (1024, 1024, 20)),
        (SD1_ROW, lambda njr: (njr.width, njr.height) == (512, 512)),
        (
            ZIMAGE_ROW,
            lambda njr: njr.backend_options["image"]["model_profile"]["id"]
            == "z_image_turbo_fp8_scaled",
        ),
    ],
)
def test_the_frozen_job_is_what_the_plan_says(
    row: dict[str, Any], check: Any, tmp_path: Path
) -> None:
    (job,) = _plan([row])
    njr = smoke.freeze_njr(job, tmp_path)
    assert njr.positive_prompt == smoke.PROMPT and njr.seed == smoke.SEED
    assert check(njr)
    assert njr.output_plan.base_output_dir == str(tmp_path)


def test_the_table_and_reports_hold_the_columns_the_owner_asked_for(tmp_path: Path) -> None:
    (job,) = _plan([SDXL_ROW])
    row = smoke.SmokeRow(
        job,
        status="completed",
        wall_seconds=41.5,
        vram_peak_mib=9000,
        ram_available_min_gb=12.5,
        pcie_width_min=16,
        output="C:/out/a.png",
    )
    table = smoke.format_table([row])
    for column in ("wall_seconds", "vram_peak_mib", "ram_available_min_gb", "output", "error"):
        assert column in table.splitlines()[0]
    smoke.write_reports([row], tmp_path, {"preflight": {}})
    csv_text = (tmp_path / "smoke_table.csv").read_text(encoding="utf-8")
    assert "41.5" in csv_text and "9000" in csv_text and "a.png" in csv_text
    assert (tmp_path / "acceptance.json").is_file()


def test_a_flat_or_unreadable_picture_is_not_counted_as_an_image(tmp_path: Path) -> None:
    from PIL import Image

    black = tmp_path / "black.png"
    Image.new("RGB", (64, 64), "black").save(black)
    noisy = tmp_path / "noisy.png"
    image = Image.new("RGB", (64, 64))
    image.putdata(
        [(x * 4 % 256, y * 4 % 256, (x + y) * 2 % 256) for y in range(64) for x in range(64)]
    )
    image.save(noisy)
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not a png")
    assert "blank" in smoke.image_problem(black)
    assert smoke.image_problem(noisy) == ""
    assert "not a readable image" in smoke.image_problem(broken)
