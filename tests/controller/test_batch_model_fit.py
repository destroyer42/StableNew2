"""BATCH-MODEL-FIT: a batch over several models queues only jobs that can run, and says what it leaves out."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import pytest

import src.main as main_module
from src.api.webui_resource_service import WebUIResourceService
from src.api.webui_resources import WebUIResource, WebUIResourceType
from src.assets.registry import AssetRegistry
from src.controller.app_controller_services import pack_model_batch_service as batch
from src.image_backends.comfy_ideogram46_profile import LATEST_IDEOGRAM46_PROFILE as IDEOGRAM
from src.image_backends.comfy_image_backend import ComfyImageBackend
from src.image_backends.comfy_klein_profile import LATEST_KLEIN_COMFY_PROFILE as KLEIN
from src.image_backends.comfy_qwen_image_profile import install_qwen_structure_lookup
from src.image_backends.forge_flux1_profile import (
    FLUX1_DEV_PROFILE_V3,
    FLUX1_SCHNELL_PROFILE_V3,
    install_variant_lookup,
)
from src.image_backends.forge_model_files import install_forge_model_files
from src.image_backends.image_backend_types import ImageExecutionRequest
from src.pipeline.execution_admission import require_execution_admission
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.pipeline_runner import PipelineRunner
from tests.assets.flux_fixtures_130 import flux1_table, write_gguf
from tests.controller.test_pack_model_batch_n5 import MODELS, Harness

SDXL = MODELS[1]
DEV = "flux1-dev-Q4_K_S.gguf"
SCHNELL = "flux1-schnell-Q5_K_S.gguf"
FLUX3 = "a_renamed_model.safetensors"
FTYPE_Q5_K_S = 16


def _harness(tmp_path: Path, size: tuple[int, int] = (1024, 1024)) -> Harness:
    harness = Harness(tmp_path)
    harness.base.draft_config.base_config["txt2img"].update(
        width=size[0], height=size[1], steps=30, cfg_scale=7.0, sampler_name="DPM++ 2M"
    )
    return harness


def _request(*models: str, packs: tuple[str, ...] = ("castles", "portraits")) -> batch.BatchRequest:
    return batch.BatchRequest(name="night run", pack_ids=packs, models=models)


def _as_the_runner_asks(record: Any) -> ImageExecutionRequest:
    """The request ``PipelineRunner`` hands the backend: the stage's own configuration and the record's size."""

    return ImageExecutionRequest(
        backend_id="comfy",
        stage_name="txt2img",
        stage_config=PipelineRunner._stage_config_for_njr(record, "txt2img"),
        output_dir=Path("unused"),
        image_name="unused",
        prompt=record.positive_prompt,
        negative_prompt=record.negative_prompt,
        selected_model=record.base_model,
        width=record.width,
        height=record.height,
        seed=record.seed,
        image_count=record.images_per_prompt,
        backend_options=thaw_json(record.backend_options),
    )


# -- 1. fixed settings ---------------------------------------------------------------------------------------------


def test_each_fixed_model_gets_its_own_settings_and_the_run_time_check_takes_them(tmp_path: Path):
    plan = _harness(tmp_path).plan(_request(KLEIN.model_name, IDEOGRAM.model_name, SDXL))
    leg = object.__new__(ComfyImageBackend)

    assert plan.jobs == 6
    checks = {
        KLEIN.model_name: (KLEIN, leg._validate_klein_comfy_request),
        IDEOGRAM.model_name: (IDEOGRAM, leg._validate_ideogram46_request),
    }
    for record in plan.records:
        if record.base_model == SDXL:
            assert (record.steps, record.cfg_scale, record.sampler_name) == (30, 7.0, "DPM++ 2M")
            continue
        profile, check = checks[record.base_model]
        assert record.steps == profile.steps
        assert record.cfg_scale == profile.cfg_scale
        assert record.sampler_name == profile.sampler
        assert record.scheduler == profile.scheduler
        check(_as_the_runner_asks(record))


def test_the_preview_and_the_job_record_show_the_fixed_settings(tmp_path: Path):
    plan = _harness(tmp_path).plan(_request(KLEIN.model_name, SDXL))

    assert f"  {KLEIN.model_name}: " + batch.describe_fixed(
        batch.fixed_settings(KLEIN.model_name)
    ) in (plan.summary_lines())
    stamped = {r.base_model: batch.batch_identity(r)["cell"] for r in batch.stamp_batch(plan, "b")}
    assert stamped[KLEIN.model_name]["fixed_settings"]["steps"] == KLEIN.steps
    assert stamped[SDXL]["fixed_settings"] == {}


def test_the_models_values_beat_the_packs_own_settings(tmp_path: Path):
    harness = _harness(tmp_path)
    source = harness.sources("castles")[0]
    source = batch.PackSource(
        source.pack_id, source.pack, {"txt2img": {"steps": 45, "cfg_scale": 5.0}}, source.rows
    )
    cells = batch.compile_cells(
        _request(KLEIN.model_name, SDXL, packs=("castles",)),
        harness.base,
        [source],
        harness.builder.build_jobs,
    )
    assert [record.steps for record in cells[0].records] == [KLEIN.steps]


def test_one_model_picked_alone_keeps_its_values_and_the_refusal(tmp_path: Path):
    plan = _harness(tmp_path).plan(_request(KLEIN.model_name))
    assert not plan.queueable
    assert "runs exactly 4 steps" in "\n".join(plan.summary_lines())


# -- 4. refused models -----------------------------------------------------------------------------------------------


def test_a_model_that_cannot_take_the_size_is_listed_once_and_the_others_queue(tmp_path: Path):
    harness = _harness(tmp_path, size=(768, 1024))
    plan = harness.plan(_request(IDEOGRAM.model_name, KLEIN.model_name, SDXL))

    lines = [line for line in plan.summary_lines() if "runs only these sizes" in line]
    assert len(lines) == 1
    assert lines[0].startswith(f"  {IDEOGRAM.model_name}: 2 job(s). ")
    assert {record.base_model for record in plan.records} == {KLEIN.model_name, SDXL}
    assert plan.jobs == 4
    assert batch.submit_batch(harness.app, plan, batch_id="b") == 4
    assert len(harness.queued()) == 4


# -- 2 and 3. what the model files say ------------------------------------------------------------------------------


def _write_flux3(path: Path) -> None:
    table = {
        "txt_in.weight": [2, 3],
        "time_in.in_layer.weight": [2, 2],
        "single_blocks.0.linear1.weight": [2, 2],
    }
    header: dict[str, Any] = {"__metadata__": {"model": "f3-image-small"}}
    end = 0
    for name, (rows, columns) in table.items():
        start, end = end, end + rows * columns * 2
        header[name] = {"dtype": "BF16", "shape": [rows, columns], "data_offsets": [start, end]}
    raw = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + bytes(end))


@pytest.fixture
def forge_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A WebUI root whose registry snapshot has no row for its files, wired as the application wires it."""

    root = tmp_path / "webui"
    models = root / "models" / "Stable-diffusion"
    models.mkdir(parents=True)
    write_gguf(models / DEV, flux1_table())
    write_gguf(models / SCHNELL, flux1_table(guidance=False), file_type=FTYPE_Q5_K_S)
    _write_flux3(models / FLUX3)
    for asset in FLUX1_DEV_PROFILE_V3.modules:
        folder = root / "models" / asset.models_subdir
        folder.mkdir(parents=True, exist_ok=True)
        (folder / asset.filename).write_bytes(b"x")

    registry = AssetRegistry(root, cache_path=tmp_path / "registry.json")
    monkeypatch.setattr("src.assets.AssetRegistry", lambda *a, **k: registry)
    variants, files = install_variant_lookup(None), install_forge_model_files(None)
    qwen = install_qwen_structure_lookup(None)
    main_module._install_image_family_lookups()
    try:
        yield root
    finally:
        install_variant_lookup(variants)
        install_forge_model_files(files)
        install_qwen_structure_lookup(qwen)


def test_a_flux1_gguf_the_registry_does_not_know_gets_its_text_encoders(
    tmp_path: Path, forge_root: Path
):
    plan = _harness(tmp_path).plan(_request(DEV, SCHNELL, packs=("castles",)))

    profiles = {
        record.base_model: thaw_json(record.backend_options)["image"].get("model_profile")
        for record in plan.records
    }
    assert profiles == {
        DEV: FLUX1_DEV_PROFILE_V3.reference(),
        SCHNELL: FLUX1_SCHNELL_PROFILE_V3.reference(),
    }


def test_a_flux1_gguf_without_an_encoder_file_is_refused_at_queue_by_name(
    tmp_path: Path, forge_root: Path
):
    encoder = FLUX1_DEV_PROFILE_V3.clip_l.filename
    harness = _harness(tmp_path)
    (record,) = harness.plan(_request(DEV, packs=("castles",))).records
    (forge_root / "models" / "text_encoder" / encoder).unlink()

    with pytest.raises(ValueError, match=encoder) as refusal:
        require_execution_admission(record)
    assert "t5xxl" not in str(refusal.value)
    plan = harness.plan(_request(DEV, SDXL))
    assert {item.base_model for item in plan.records} == {SDXL}
    assert any(DEV in line and encoder in line for line in plan.summary_lines())


def test_flux3_is_refused_from_its_header_whatever_its_name(tmp_path: Path, forge_root: Path):
    plan = _harness(tmp_path).plan(_request(FLUX3, SDXL))

    assert {record.base_model for record in plan.records} == {SDXL}
    assert any(
        line.startswith(f"  {FLUX3}: 2 job(s). This is a FLUX.3 model")
        for line in plan.summary_lines()
    )


def test_the_picker_blocks_flux3_and_only_warns_about_another_unknown_layout(
    forge_root: Path, monkeypatch: pytest.MonkeyPatch
):
    folder = forge_root / "models" / "Stable-diffusion"
    unknown = folder / "unknown.safetensors"
    unknown.write_bytes((folder / FLUX3).read_bytes().replace(b"f3-image-small", b"x9-image-small"))
    service = WebUIResourceService(client=None, webui_root=forge_root)
    entries = [
        WebUIResource(WebUIResourceType.MODEL, path.stem, path.stem, {"path": str(path)})
        for path in (folder / FLUX3, unknown)
    ]
    blocked, warned = service._classify_pickers(lambda: entries, vae=False)

    assert "FLUX.3" in blocked.picker.refusal and not blocked.picker.warning
    assert warned.picker.refusal and warned.picker.warning
