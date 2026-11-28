"""CODE-HEALTH slice 1: how every executor stage ends when it is cancelled or fails.

Slice 1 removes the executor's unread stage-event record, whose calls sat in each stage's ``except`` and ``finally``
blocks. These characterization tests were written first and pin the outcomes those blocks decide: a cancellation
propagates (the generic handler never turns it into "no output"), and an unexpected error ends the stage with ``None``
and a recorded reason.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from src.controller.runtime_state import CancellationError, CancelToken
from src.pipeline.executor import Pipeline
from src.video.svd_errors import SVDInputError

STAGES = ("txt2img", "img2img", "upscale", "adetailer", "svd_native")


def _run_stage(pipeline: Pipeline, stage: str, tmp_path: Path, cancel_token: CancelToken | None):
    source = tmp_path / "source.png"
    if stage == "txt2img":
        return pipeline.run_txt2img_stage(
            "p", "n", {}, tmp_path, "image", cancel_token=cancel_token
        )
    if stage == "img2img":
        return pipeline.run_img2img_stage(
            source, "p", {}, tmp_path, "image", cancel_token=cancel_token
        )
    if stage == "upscale":
        return pipeline.run_upscale_stage(source, {}, tmp_path, "image", cancel_token=cancel_token)
    if stage == "adetailer":
        return pipeline.run_adetailer_stage(
            source, {}, tmp_path, "image", cancel_token=cancel_token
        )
    return pipeline.run_svd_native_stage(
        input_image_path=source,
        stage_config={},
        output_dir=tmp_path,
        job_id="job-1",
        cancel_token=cancel_token,
    )


@pytest.fixture
def pipeline() -> Pipeline:
    return Pipeline(Mock(), Mock())


@pytest.mark.parametrize("stage", STAGES)
def test_a_cancelled_stage_raises_instead_of_reporting_no_output(
    pipeline: Pipeline, stage: str, tmp_path: Path
) -> None:
    token = CancelToken()
    token.cancel()

    with pytest.raises(CancellationError):
        _run_stage(pipeline, stage, tmp_path, token)

    assert pipeline.take_no_output_reason() is None


@pytest.mark.parametrize("stage", STAGES)
def test_an_unexpected_error_ends_the_stage_with_no_output_and_a_reason(
    pipeline: Pipeline, stage: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "_ensure_not_cancelled", Mock(side_effect=RuntimeError("boom")))

    assert _run_stage(pipeline, stage, tmp_path, None) is None

    reason = pipeline.take_no_output_reason()
    assert reason is not None
    assert reason.startswith(f"{stage}: stage failed")


def test_a_typed_svd_error_is_raised_rather_than_reported_as_no_output(
    pipeline: Pipeline, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        pipeline, "_ensure_not_cancelled", Mock(side_effect=SVDInputError("bad source"))
    )

    with pytest.raises(SVDInputError):
        _run_stage(pipeline, "svd_native", tmp_path, None)
