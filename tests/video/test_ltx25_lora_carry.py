"""VIDEO-LORA-LTX25-CARRY: the LTX-2 LoRA goes with a clip that is made again, continued or part of a sequence, held to
the file it ran with; the registry is asked once per submit; records without the key are unchanged."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.assets import AssetRegistry
from src.pipeline.video_sequence_executor import segment_overrides
from src.video import ltx25_loras
from src.video.ltx25_loras import (
    LTX_LORA_WORKFLOWS,
    LTX_LORAS_KEY,
    carry_ltx_loras,
    resolve_ltx_loras,
)
from src.video.motion_rerun import IntentSnapshot, rerun_edits, rerun_form_state
from src.video.sequence_plan import SegmentSpec, SequencePlan
from src.video.wan_helper_loras import check_sequence_helpers
from tests.video.test_ltx25_loras import _write_lora

WORKFLOW, VERSION = sorted(LTX_LORA_WORKFLOWS)[0]
SPEC = SimpleNamespace(workflow_id=WORKFLOW, workflow_version=VERSION, display_name="LTX")
OLD = SimpleNamespace(workflow_id=WORKFLOW, workflow_version="1.0.0", display_name="LTX old")
CHOICE = [{"name": "style.safetensors", "strength": 0.6}]


@pytest.fixture
def loras(tmp_path, monkeypatch):
    """A real registry over a temporary folder, counting its refreshes."""

    _write_lora(tmp_path, "style.safetensors", "LTX-2")
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "cache.json")
    calls: list[int] = []
    real = registry.refresh
    monkeypatch.setattr(registry, "refresh", lambda **kw: calls.append(1) or real(**kw))
    monkeypatch.setattr("src.assets.AssetRegistry", lambda *_a, **_k: registry)
    monkeypatch.setattr(ltx25_loras, "_KNOWN", {})
    return SimpleNamespace(root=tmp_path, calls=calls)


def test_preview_and_build_ask_the_registry_once(loras) -> None:
    frozen = resolve_ltx_loras(SPEC, CHOICE)
    assert resolve_ltx_loras(SPEC, frozen) == frozen
    assert carry_ltx_loras(SPEC, frozen)[0][0]["sha256"] == frozen[0]["sha256"]
    assert len(loras.calls) == 1


def test_a_replaced_or_missing_file_is_looked_up_again_and_refused(loras) -> None:
    frozen = resolve_ltx_loras(SPEC, CHOICE)
    path = loras.root / "models" / "Lora" / "style.safetensors"
    path.write_bytes(path.read_bytes() + b"more")
    with pytest.raises(ValueError, match="has changed since"):
        resolve_ltx_loras(SPEC, frozen)
    assert resolve_ltx_loras(SPEC, CHOICE)[0]["sha256"] != frozen[0]["sha256"], "picked anew"
    path.unlink()
    slots, why = carry_ltx_loras(SPEC, frozen)
    assert slots == [] and "style" in why


def test_a_version_without_the_slot_says_so(loras) -> None:
    frozen = resolve_ltx_loras(SPEC, CHOICE)
    slots, why = carry_ltx_loras(OLD, frozen)
    assert slots == [] and "does not take a LoRA" in why
    assert carry_ltx_loras(OLD, None) == ([], "")


def _snapshot(**extra) -> IntentSnapshot:
    fields = dict.fromkeys(IntentSnapshot.__dataclass_fields__, "")
    fields.update(
        preset_version=None, frame_count=None, fps=None, seed=None, smoothing=False,
        operator_controls={}, driver=None, finishing={}, helper_loras=(), ltx_loras=(),
        smoothing_multiplier=None,
    )  # fmt: skip
    return IntentSnapshot(**{**fields, **extra})


def test_again_restores_the_slot_and_an_old_job_has_no_key() -> None:
    slot = {**CHOICE[0], "sha256": "a" * 64}
    parent = _snapshot(ltx_loras=(slot,))
    form = rerun_form_state(parent)
    assert form[LTX_LORAS_KEY] == [slot]
    assert LTX_LORAS_KEY not in rerun_edits(parent, form)
    assert LTX_LORAS_KEY in rerun_edits(parent, {**form, LTX_LORAS_KEY: None})
    assert LTX_LORAS_KEY not in rerun_form_state(_snapshot())


def _segment(index: int, **extra) -> SegmentSpec:
    return SegmentSpec(
        index=index, seed=1, frame_count=25, anchor_policy="source", workflow_id=WORKFLOW,
        workflow_version=VERSION, **extra,
    )  # fmt: skip


def test_a_segment_keeps_its_record_and_an_older_one_keeps_its_shape() -> None:
    record = ({**CHOICE[0], "sha256": "a" * 64},)
    stored = _segment(0, ltx_loras=record).to_dict()
    assert SegmentSpec.from_dict(stored).ltx_loras == record
    assert LTX_LORAS_KEY not in _segment(0).to_dict()


def test_segments_state_the_lora_and_an_old_plan_inherits() -> None:
    record = ({**CHOICE[0], "sha256": "a" * 64},)
    with_lora, without = _segment(0, ltx_loras=record), _segment(1)
    plan = SimpleNamespace(
        stage="video_workflow", segments=(with_lora, without), experimental_opt_in=False,
        identity=None, has_drivers=False,
    )  # fmt: skip
    assert segment_overrides(plan, with_lora)[LTX_LORAS_KEY] == [dict(record[0])]
    assert segment_overrides(plan, without)[LTX_LORAS_KEY] is None
    plan.segments = (without,)
    assert LTX_LORAS_KEY not in segment_overrides(plan, without)
    problems = SequencePlan._validate_block(
        SimpleNamespace(segments=(with_lora, without), storyboard=None), LTX_LORAS_KEY, "it is", "x"
    )
    assert "state none" in problems[0]
    with pytest.raises(ValueError, match="LTX LoRAs in a sequence"):
        check_sequence_helpers(
            {"segments": [with_lora.to_dict(), without.to_dict()]},
            record,
            LTX_LORAS_KEY,
            "LTX LoRAs",
        )
