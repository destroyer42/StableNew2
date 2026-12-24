"""PMF-BATCH-SETTINGS: a packs x models batch applies a pack's own ``model_settings`` for each model's family."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from src.controller.app_controller_services import pack_model_batch_service as batch
from src.controller.app_controller_services.gui_config_service import build_stage_overrides
from tests.controller.test_pack_model_batch_extras import (  # noqa: F401 - the fixture
    KLEIN,
    PONY,
    SD15,
    SDXL,
    SETTINGS,
    _plan,
    _write,
    harness,
)
from tests.controller.test_pack_model_batch_n5 import Harness

OWN = {"flux2_klein": {"txt2img": {"width": 768, "height": 640, "steps": 17}}}


def _settings(harness: Harness, model_settings: dict[str, Any]) -> None:  # noqa: F811
    _write(harness, loras={})
    path = harness.packs["castles"].path
    document = json.loads(path.read_text("utf-8"))
    document["model_settings"] = model_settings
    path.write_text(json.dumps(document), "utf-8")


def _record(plan: batch.BatchPlan, model: str) -> Any:
    return next(cell for cell in plan.cells if cell.model == model).records[0]


def test_a_model_gets_the_packs_own_settings_for_its_family(harness: Harness) -> None:  # noqa: F811
    _settings(harness, OWN)
    record = _record(_plan(harness, KLEIN), KLEIN)

    assert (record.width, record.height) == (768, 640)
    assert record.sampler_name == SETTINGS["sampler_name"]  # the rest is still the model's


def test_the_batch_records_the_values_the_job_runs_with(harness: Harness) -> None:  # noqa: F811
    _settings(harness, OWN)
    [record] = batch.stamp_batch(_plan(harness, KLEIN), "b")
    cell = record.extra_metadata[batch.BATCH_METADATA_KEY]["cell"]

    assert cell["pack_settings"] is True
    assert (cell["model_settings"]["steps"], record.width) == (17, 768)


def test_the_pipeline_override_still_wins_for_an_sdxl_model(harness: Harness) -> None:  # noqa: F811
    _settings(harness, {"sdxl": {"txt2img": {"steps": 17, "width": 640}}})
    harness.base = batch.BatchBase(
        draft_config=replace(
            harness.base.draft_config,
            stage_overrides=build_stage_overrides({"txt2img": {"steps": 41, "seed": -1}}),
        ),
        stage_flags=harness.base.stage_flags,
        randomizer_metadata=harness.base.randomizer_metadata,
        recipe_context=harness.base.recipe_context,
    )
    record = _record(_plan(harness, SDXL), SDXL)

    assert (record.steps, record.width) == (41, 640)


@pytest.mark.parametrize("own", [{}, {"z_image": {"txt2img": {"steps": 17}}}])
def test_a_pack_without_settings_for_the_family_queues_the_same_jobs(
    harness: Harness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    own: dict[str, Any],
) -> None:
    """Byte for byte what the batch queued before it read ``model_settings`` at all."""

    _settings(harness, own)
    models = (SDXL, PONY, SD15, KLEIN)

    def queued() -> list[dict[str, Any]]:
        documents = []
        for record in batch.stamp_batch(_plan(harness, *models), "b"):
            document = json.loads(json.dumps(record.to_dict(), default=str))
            document.pop("job_id", None)
            document.get("provenance", {}).pop("seed", None)
            documents.append(document)
        return documents

    now = queued()
    monkeypatch.setattr(batch, "pack_family_settings", lambda _path, _family: None)
    assert json.dumps(now, sort_keys=True) == json.dumps(queued(), sort_keys=True)
