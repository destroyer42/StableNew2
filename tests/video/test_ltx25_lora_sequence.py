"""VIDEO-LORA-LTX25-CARRY through a whole sequence build. Real builder and registry over a temporary folder; no
ComfyUI, model file or GPU."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.video.ltx25_loras import LTX_LORAS_KEY, resolve_ltx_loras
from src.video.sequence_plan import SequencePlanError
from tests.pipeline.test_pr_vid_seq_330_runner import _png
from tests.video.test_lim_seq_helper_loras import _controller, _form, _plan, _stage
from tests.video.test_ltx25_lora_carry import CHOICE, SPEC, loras  # noqa: F401

# The image-to-video member of LTX_LORA_WORKFLOWS: the first-and-last-frame one needs an end image too.
WORKFLOW, VERSION = "ltx25_distilled_i2v_v1", "1.3.0"
NO_SLOT = {"workflow_id": "wan22_ti2v_5b_i2v_v1", "workflow_version": "1.3.0"}
FRAMES = 25


def _build(tmp_path: Path, second: dict[str, Any] | None = None, **form: Any) -> Any:
    source = _png(tmp_path / "source.png", 9, (1344, 768))
    segments = [{"frame_count": FRAMES, "seed": 1}, {"frame_count": FRAMES, "seed": 2}]
    segments[1].update(second or {})
    return _controller(tmp_path).build_sequence_job(
        source_image_path=str(source),
        form_data=_form(workflow_id=WORKFLOW, workflow_version=VERSION, frame_count=FRAMES, **form),
        sequence_intent={"segments": segments, "assembly": {"enabled": False}},
    )


def test_every_segment_keeps_the_lora_and_its_hash(tmp_path: Path, loras) -> None:  # noqa: F811
    built = _build(tmp_path, **{LTX_LORAS_KEY: CHOICE})

    [record] = resolve_ltx_loras(SPEC, CHOICE)
    assert _stage(built.njr)[LTX_LORAS_KEY] == [record]
    assert [s[LTX_LORAS_KEY] for s in _plan(built.njr)["segments"]] == [[record]] * 2


def test_a_sequence_without_a_lora_has_no_key(tmp_path: Path, loras) -> None:  # noqa: F811
    built = _build(tmp_path)

    assert LTX_LORAS_KEY not in _stage(built.njr)
    assert all(LTX_LORAS_KEY not in segment for segment in _plan(built.njr)["segments"])


def test_a_segment_whose_engine_takes_no_lora_is_refused(tmp_path: Path, loras) -> None:  # noqa: F811
    with pytest.raises((SequencePlanError, ValueError), match="LoRA"):
        _build(tmp_path, second=NO_SLOT, **{LTX_LORAS_KEY: CHOICE})
