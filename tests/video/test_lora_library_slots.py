"""V64-LORA-LIBRARY: an imported LoRA in the Wan2.2 helper slots, from submit to dispatch, like a built-in helper."""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.batch_inbox import validator
from src.assets import lora_library as library
from src.video import wan_helper_loras as helpers
from src.video.workflow_catalog_wan_a14b import WAN_A14B_HIGH_LORA, WAN_A14B_LOW_LORA
from tests.helpers.tiny_lora import write_lora
from tests.video.test_vid_clip_370_candidate_specs import _a14b_request
from tests.video.test_vid_warm_373_a14b_reuse import _no_encode as _no_encode
from tests.video.test_wan_lora_helper_slots import DR, _backend, _chain, _graph, _spec


def _imported(loras: Any, name: str, expert: str, fill: int = 0) -> library.ImportedLora:
    source = write_lora(loras / f"{name}.safetensors", fill=fill)
    return library.import_lora(source, label=name, expert=expert, folders=[loras])


@pytest.fixture
def pair(tmp_path) -> Any:
    loras = tmp_path / "loras"
    return SimpleNamespace(
        high=_imported(loras, "mine-high", "high"),
        both=_imported(loras, "mine-both", "both", 1),
        loras=loras,
    )


def test_imported_loras_are_offered_beside_the_built_in_ones(pair) -> None:
    offered = helpers.helper_lora_projection(_spec())["helpers"]
    assert [item["id"] for item in offered[:-2]] == [
        item.helper_id for item in helpers.WAN_HELPER_LORAS
    ]
    assert offered[-2:] == [
        {"id": pair.high.id, "label": "mine-high", "default": 0.8, "halves": ["high"]},
        {"id": pair.both.id, "label": "mine-both", "default": 0.8, "halves": ["high", "low"]},
    ]


def test_both_slots_chain_imported_loras_on_the_chosen_expert(pair, tmp_path) -> None:
    request = _a14b_request(tmp_path)
    slots = [{"helper": pair.high.id}, {"helper": pair.both.id, "high": 0.5, "low": 0.4}]
    request.stage_config[helpers.HELPER_LORAS_KEY] = helpers.resolve_helper_loras(_spec(), slots)
    graph = _graph(_spec(), request)
    assert _chain(graph, "5") == [
        (WAN_A14B_HIGH_LORA, 1.0),
        ("mine-high.safetensors", 0.8),
        ("mine-both.safetensors", 0.5),
    ]
    assert _chain(graph, "6") == [(WAN_A14B_LOW_LORA, 1.0), ("mine-both.safetensors", 0.4)]
    beside = helpers.resolve_helper_loras(
        _spec(), [{"helper": DR, "high": 0.3}, {"helper": pair.high.id}]
    )
    assert [slot["helper"] for slot in beside] == [DR, pair.high.id]


def test_the_other_expert_is_refused(pair) -> None:
    with pytest.raises(ValueError, match="mine-high has no low-noise file"):
        helpers.resolve_helper_loras(_spec(), [{"helper": pair.high.id, "low": 0.5}])


@pytest.mark.parametrize("damage", ["changed", "missing", "removed", "unreadable"])
def test_submit_and_a_queued_job_both_refuse_a_file_that_is_not_the_imported_one(
    pair, damage
) -> None:
    slots = [{"helper": pair.high.id}]
    frozen = helpers.resolve_helper_loras(_spec(), slots)
    reason = {"removed": "no longer in the LoRA library", "unreadable": "cannot be read"}.get(
        damage, damage
    )
    path = pair.loras / "mine-high.safetensors"
    if damage == "changed":
        write_lora(path, fill=7)
    elif damage == "missing":
        path.unlink()
    elif damage == "removed":
        library.remove_lora(pair.high.id)
    else:
        library.library_path().write_text("{", encoding="utf-8")

    with pytest.raises(ValueError, match=reason):
        helpers.resolve_helper_loras(_spec(), slots)
    with pytest.raises(ValueError, match=reason):
        helpers.verified_record(_spec(), frozen)
    kept, why = helpers.carry_helper_loras(_spec(), frozen)  # a continued clip says why it has none
    assert kept == [] and reason in why


def test_a_renamed_lora_still_runs_in_a_queued_job(pair) -> None:
    frozen = helpers.resolve_helper_loras(_spec(), [{"helper": pair.high.id}])
    library.rename_lora(pair.high.id, "New name")
    assert helpers.verified_record(_spec(), frozen) == frozen


@pytest.mark.usefixtures("_no_encode")
@pytest.mark.parametrize("damage", [None, "same size and time", "second folder"])
def test_the_run_time_check_hashes_what_comfyui_would_serve(tmp_path, damage) -> None:
    backend, client, loras = _backend(tmp_path, ["mine.safetensors"])
    item = _imported(loras, "mine", "both")
    request = _a14b_request(tmp_path)
    request.stage_config[helpers.HELPER_LORAS_KEY] = helpers.resolve_helper_loras(
        _spec(), [{"helper": item.id}]
    )
    request.output_dir = tmp_path / "run"
    if damage is None:
        backend.execute(None, request)
        (queued,) = client.queued
        assert _chain(queued["prompt"], "6")[1:] == [("mine.safetensors", 0.8)]
        return
    if damage == "second folder":
        other = write_lora(tmp_path / "second" / "mine.safetensors", fill=9)
        frozen = request.stage_config[helpers.HELPER_LORAS_KEY]
        issues = helpers.helper_file_issues(frozen, [loras, other.parent])
        assert issues and all("SHA-256 differs" in issue for issue in issues)
        return
    path = write_lora(loras / "mine.safetensors", fill=9)
    os.utime(path, ns=(item.mtime_ns, item.mtime_ns))
    with pytest.raises(ValueError, match="SHA-256 differs"):
        backend.execute(None, request)
    assert not client.queued


def test_the_batch_inbox_takes_an_imported_lora(pair) -> None:
    assert validator._loras([{"helper": pair.high.id, "high": 0.5}]) == (
        {"helper": pair.high.id, "high": 0.5},
    )
    library.remove_lora(pair.high.id)
    with pytest.raises(validator.BatchRejected):
        validator._loras([{"helper": pair.high.id}])
