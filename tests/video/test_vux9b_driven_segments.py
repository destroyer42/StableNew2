"""VUX-9b: driven segments in sequences -- the plan schema, admission and the per-segment overrides.

No GPU, runtime or network.  Drivers are small files with a ``.mp4`` suffix; a prepared window is a well-formed
preparation record over real files (``prepared_record``), so the builder's own ``validate_prepared_record`` checks it.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.pipeline.video_sequence_executor import apply_stage_overrides, segment_overrides
from src.video.motion_alignment_preparation import ALIGNED_SCHEMA
from src.video.motion_source_plan import SCHEMA, motion_source_contract
from src.video.sequence_admission import (
    freeze_sequence_plan,
    verify_segment_drivers,
    workflow_segment_errors,
)
from src.video.sequence_plan import (
    ANCHOR_CARRY,
    ANCHOR_SOURCE,
    STAGE_SVD_NATIVE,
    STAGE_VIDEO_WORKFLOW,
    SegmentDriver,
    SegmentSpec,
    SequencePlan,
    SequencePlanError,
)
from src.video.workflow_registry import build_default_workflow_registry

ANIMATE = ("wan_animate2_drive_i2v_v1", "1.3.0")
TI2V = ("wan22_ti2v_5b_i2v_v1", "1.3.0")
PROMPT_MODE = ("wan_animate2_prompt_i2v_v1", "1.0.0")
#: ``plan_sha256`` of ``_golden_plan()`` computed with the ``origin/main`` sequence_plan.py before VUX-9b.
GOLDEN_DIGEST = "56b4dd73e0525a361c97f71d5b1a280881c64662421e3e3515c66811a0608b8a"
CONTROLS = {
    "pose_prompt": "dancing",
    "pose_strength": 1.0,
    "pose_start_percent": 0.0,
    "pose_end_percent": 1.0,
    "reference_image_strength": 1.0,
}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _Offerable:
    """The registry view a controller hands admission: experimental specs are offerable, never disabled ones."""

    def __init__(self) -> None:
        self._registry = build_default_workflow_registry()

    def get(self, workflow_id: str, version: str | None = None) -> Any:
        return self._registry.get_offerable(workflow_id, version)


def driver_file(path: Path, payload: bytes = b"driver") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def prepared_record(
    root: Path, original: Path, frames: int, *, start: int = 0, workflow: tuple[str, str] = ANIMATE
) -> dict[str, Any]:
    """A preparation record of ``frames`` frames cut from ``original`` at ``start`` (content-addressed clip)."""

    payload = f"{original.name}:{start}:{frames}".encode()
    digest = hashlib.sha256(payload).hexdigest()
    derived = root / "prepared_driving_videos" / f"{digest}.mp4"
    derived.parent.mkdir(parents=True, exist_ok=True)
    derived.write_bytes(payload)
    spec = _Offerable().get(*workflow)
    return {
        "schema": SCHEMA,
        "original": {"path": str(original), "sha256": _sha(original)},
        "derived": {"path": str(derived), "sha256": digest, "frames": frames},
        "settings": {"start_frame": start, "end_frame": start + frames, "fps_conversion": "none"},
        "contract": motion_source_contract(spec, frames).to_record(),
        "plan": {"source_indices": list(range(start, start + frames))},
    }


def _golden_plan(**segment_one: Any) -> SequencePlan:
    return SequencePlan(
        sequence_id="golden-seq",
        stage=STAGE_VIDEO_WORKFLOW,
        fps=24,
        segments=(
            SegmentSpec(
                index=0,
                seed=11,
                frame_count=49,
                anchor_policy=ANCHOR_SOURCE,
                workflow_id=TI2V[0],
                workflow_version=TI2V[1],
                prompt="she waves",
                negative_prompt="blur",
            ),
            SegmentSpec(
                index=1,
                seed=22,
                frame_count=17,
                anchor_policy=ANCHOR_CARRY,
                workflow_id=TI2V[0],
                workflow_version=TI2V[1],
                prompt="she turns",
                overlap_frames=1,
                **segment_one,
            ),
        ),
        source={"path": "C:/src.png", "sha256": "a" * 64},
        target_width=480,
        target_height=832,
    )


def _driver(**kw: Any) -> SegmentDriver:
    values: dict[str, Any] = {
        "pose_path": "C:/driver.mp4",
        "pose_sha256": "b" * 64,
        "window_start": 0,
        "window_end": 17,
        "controls": dict(CONTROLS),
    }
    values.update(kw)
    return SegmentDriver(**values)


# ----------------------------------------------------------------------------- the plan schema


def test_a_plan_without_drivers_keeps_its_pre_vux9b_digest_and_shape() -> None:
    plan = _golden_plan()

    assert plan.plan_sha256() == GOLDEN_DIGEST
    frozen = plan.to_dict()
    assert all("driver" not in segment for segment in frozen["segments"])
    assert SequencePlan.from_dict(frozen) == plan  # a stored job's plan still loads and verifies
    assert plan.has_drivers is False


def test_a_driver_block_is_frozen_into_the_digest_and_round_trips() -> None:
    plan = _golden_plan(driver=_driver())
    frozen = plan.to_dict()

    assert plan.plan_sha256() != GOLDEN_DIGEST
    assert frozen["segments"][1]["driver"]["window_end"] == 17
    assert SequencePlan.from_dict(frozen) == plan and plan.validate() == []
    assert plan.has_drivers is True
    altered = {**frozen, "segments": [frozen["segments"][0], {**frozen["segments"][1]}]}
    altered["segments"][1]["driver"] = {**frozen["segments"][1]["driver"], "window_end": 18}
    with pytest.raises(SequencePlanError, match="digest"):
        SequencePlan.from_dict(altered)
    with pytest.raises(SequencePlanError, match="unknown segment driver"):
        SegmentDriver.from_dict({**_driver().to_dict(), "strength": 2})


@pytest.mark.parametrize(
    ("driver", "needle"),
    [
        (_driver(window_end=21), "holds 21 frames but the segment generates 17"),
        (_driver(window_start=5, window_end=22), "needs a prepared clip"),
        (_driver(pose_sha256="nope"), "no recorded SHA-256"),
        (_driver(window_start=-1, window_end=16), "empty or starts before 0"),
        (
            _driver(
                prepared_motion_source={"derived": {"path": "C:/other.mp4", "sha256": "b" * 64}}
            ),
            "not the prepared clip its record describes",
        ),
    ],
)
def test_a_malformed_driver_is_refused_by_validation(driver: SegmentDriver, needle: str) -> None:
    assert any(needle in error for error in _golden_plan(driver=driver).validate())


def test_native_svd_segments_follow_no_driver() -> None:
    plan = SequencePlan(
        sequence_id="svd",
        stage=STAGE_SVD_NATIVE,
        backend="svd_native",
        fps=6,
        segments=(
            SegmentSpec(
                index=0,
                seed=1,
                frame_count=25,
                anchor_policy=ANCHOR_SOURCE,
                driver=_driver(window_end=25),
            ),
        ),
    )
    assert any("only a Comfy workflow segment" in error for error in plan.validate())


# ----------------------------------------------------------------------------- admission rules per segment


def test_animate2_is_a_segment_only_with_a_driver_block() -> None:
    registry = _Offerable()
    animate, ti2v = registry.get(*ANIMATE), registry.get(*TI2V)

    assert (
        workflow_segment_errors(
            animate, ti2v, 17, 24, experimental_opt_in=True, driven=True, target_size=(480, 832)
        )
        == []
    )
    refused = " ".join(workflow_segment_errors(animate, ti2v, 17, 24, experimental_opt_in=True))
    assert "requires" in refused and "pose_video" in refused and "operator controls" in refused
    assert "takes no driving video" in " ".join(
        workflow_segment_errors(ti2v, ti2v, 17, 24, driven=True)
    )


def test_the_size_rule_is_the_plans_frozen_target_size() -> None:
    registry = _Offerable()
    ti2v = registry.get(*TI2V)
    full_picture = registry.get("wan22_i2v_a14b_4step_full_picture_v1", "1.1.0")
    hd = registry.get("wan22_ti2v_5b_i2v_720p_v1", "1.0.0")

    def size_errors(spec: Any, target: tuple[int, int] | None) -> list[str]:
        return [
            e
            for e in workflow_segment_errors(spec, ti2v, 17, 16, target_size=target)
            if "prepares its source differently" in e
        ]

    assert size_errors(full_picture, (480, 832)) == []  # it can frame 480x832 too
    assert size_errors(full_picture, (624, 624)) == []
    assert size_errors(hd, (480, 832))  # 720p cannot
    assert size_errors(full_picture, None)  # without a frozen size the offered sizes must be equal


def _intent(*segments: dict[str, Any]) -> dict[str, Any]:
    return {"segments": list(segments), "assembly": {"clip_name": "two", "quality": "draft"}}


def _freeze(intent: dict[str, Any], **kw: Any) -> SequencePlan:
    values: dict[str, Any] = {
        "stage": STAGE_VIDEO_WORKFLOW,
        "fps": 24,
        "base_prompt": "she dances",
        "base_workflow": TI2V,
        "registry": _Offerable(),
        "target_size": (480, 832),
        "experimental_opt_in": True,
    }
    return freeze_sequence_plan(intent, **{**values, **kw})


def _freezer(calls: list[dict[str, Any]]) -> Any:
    def freeze(spec: Any, raw: Any, *, frame_count: int, prompt: str) -> SegmentDriver:
        calls.append({"workflow": spec.workflow_id, "frame_count": frame_count, "prompt": prompt})
        return SegmentDriver(
            pose_path=str(raw["pose_video_path"]),
            pose_sha256="c" * 64,
            window_start=raw["window_start"],
            window_end=raw["window_end"],
            controls=dict(raw.get("operator_controls") or CONTROLS),
        )

    return freeze


def _driven(frames: int = 17, start: int = 0, **kw: Any) -> dict[str, Any]:
    return {
        "workflow_id": ANIMATE[0],
        "workflow_version": ANIMATE[1],
        "frame_count": frames,
        "driver": {
            "pose_video_path": "C:/driver.mp4",
            "window_start": start,
            "window_end": start + frames,
            "operator_controls": dict(CONTROLS),
            **kw,
        },
    }


def test_admission_freezes_each_driven_segments_driver_through_the_freezer() -> None:
    calls: list[dict[str, Any]] = []
    plan = _freeze(
        _intent({"frame_count": 49, "prompt": "she stands"}, {**_driven(), "prompt": "she dances"}),
        freeze_driver=_freezer(calls),
    )

    assert calls == [{"workflow": ANIMATE[0], "frame_count": 17, "prompt": "she dances"}]
    assert plan.segments[0].driver is None and plan.segments[1].driver is not None
    assert plan.segments[1].driver.controls == CONTROLS
    assert [s.workflow_id for s in plan.segments] == [TI2V[0], ANIMATE[0]]


def test_admission_refuses_drivers_it_cannot_carry() -> None:
    with pytest.raises(SequencePlanError, match="cannot supply a driving video per segment"):
        _freeze(_intent({"frame_count": 49}, _driven()))
    with pytest.raises(SequencePlanError, match="unknown segment 1 driver"):
        _freeze(_intent({"frame_count": 49}, _driven(strength=2)), freeze_driver=_freezer([]))
    with pytest.raises(SequencePlanError, match="takes no driving video"):
        _freeze(
            _intent(
                {"frame_count": 49},
                {**_driven(), "workflow_id": TI2V[0], "workflow_version": TI2V[1]},
            ),
            freeze_driver=_freezer([]),
        )
    with pytest.raises(SequencePlanError, match="only the first segment"):
        _freeze(
            _intent(
                {"frame_count": 49}, _driven(prepared_motion_source={"schema": ALIGNED_SCHEMA})
            ),
            freeze_driver=_freezer([]),
        )
    # Animate-2 without a driver block is still refused exactly as before.
    with pytest.raises(SequencePlanError, match="operator controls"):
        _freeze(
            _intent(
                {"frame_count": 49},
                {"frame_count": 17, "workflow_id": ANIMATE[0], "workflow_version": ANIMATE[1]},
            ),
            freeze_driver=_freezer([]),
        )


def test_a_driven_plan_never_runs_the_retired_animate2_prompt_mode() -> None:
    prompt_mode = {
        "frame_count": 17,
        "workflow_id": PROMPT_MODE[0],
        "workflow_version": PROMPT_MODE[1],
    }

    with pytest.raises(SequencePlanError, match="31 of 31"):
        _freeze(
            _intent(_driven(), {**prompt_mode, "prompt": "she walks"}),
            base_workflow=ANIMATE,
            freeze_driver=_freezer([]),
        )


def test_svd_sequences_take_no_driver() -> None:
    with pytest.raises(SequencePlanError, match="native SVD follows no driving video"):
        freeze_sequence_plan(
            {"segments": [{"frame_count": 25, "driver": {"window_start": 0}}]},
            stage=STAGE_SVD_NATIVE,
            fps=6,
        )


# ----------------------------------------------------------------------------- execution: overrides and checks


def test_a_plan_without_drivers_dispatches_exactly_the_old_overrides() -> None:
    plan = _golden_plan()
    assert segment_overrides(plan, plan.segments[1], base_controls=["pose_video", "prompt"]) == {
        "seed": 22,
        "frame_count": 17,
        "prompt": "she turns",
        "negative_prompt": "",
        "workflow_id": TI2V[0],
        "workflow_version": TI2V[1],
        "video_execution": {
            "workflow_id": TI2V[0],
            "workflow_version": TI2V[1],
            "experimental_opt_in": False,
        },
    }


def test_every_segment_of_a_driven_plan_states_its_own_driver() -> None:
    plan = _golden_plan(driver=_driver(prepared_motion_source=None))
    base = {
        "pose_video_path": "C:/segment0.mp4",
        "pose_video_sha256": "d" * 64,
        "operator_controls": {"pose_prompt": "old", "pose_strength": 0.5},
        "motion_source_preparation": {"derived": {"path": "C:/segment0.mp4"}},
        "video_execution": {"controls": ["pose_video", "prompt", "source_image"]},
    }
    base_controls = base["video_execution"]["controls"]

    prompt_only = apply_stage_overrides(
        base,
        segment_overrides(plan, plan.segments[0], base_controls=base_controls),
        stage=STAGE_VIDEO_WORKFLOW,
    )
    driven = apply_stage_overrides(
        base,
        segment_overrides(plan, plan.segments[1], base_controls=base_controls),
        stage=STAGE_VIDEO_WORKFLOW,
    )

    assert prompt_only["pose_video_path"] is None and prompt_only["operator_controls"] is None
    assert prompt_only["motion_source_preparation"] is None
    assert prompt_only["video_execution"]["controls"] == ["prompt", "source_image"]
    assert (driven["pose_video_path"], driven["pose_video_sha256"]) == ("C:/driver.mp4", "b" * 64)
    assert driven["operator_controls"] == CONTROLS  # replaced whole, never merged with segment 0's
    assert driven["video_execution"]["controls"] == ["pose_video", "prompt", "source_image"]
    assert prompt_only["video_execution"]["experimental_opt_in"] is plan.experimental_opt_in
    assert base["operator_controls"] == {
        "pose_prompt": "old",
        "pose_strength": 0.5,
    }  # never mutated


def test_a_changed_or_missing_driver_is_refused_before_a_segment_runs(tmp_path: Path) -> None:
    original = driver_file(tmp_path / "walk.mp4")
    record = prepared_record(tmp_path, original, 17, start=80)
    derived = Path(record["derived"]["path"])
    driver = SegmentDriver(
        pose_path=str(derived),
        pose_sha256=record["derived"]["sha256"],
        window_start=80,
        window_end=97,
        prepared_motion_source=record,
        controls=dict(CONTROLS),
    )
    plan = _golden_plan(driver=driver)
    assert plan.validate() == []

    verify_segment_drivers(plan)
    verify_segment_drivers(plan, from_segment=2)  # nothing left to check
    original.write_bytes(b"another driver")
    with pytest.raises(SequencePlanError, match="segment 1 original driving video changed"):
        verify_segment_drivers(plan)
    derived.unlink()
    with pytest.raises(SequencePlanError, match="segment 1 driving video is missing"):
        verify_segment_drivers(plan)


def _png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (480, 832), (10, 20, 30)).save(path)
    return path


def test_the_builder_freezes_one_prepared_driver_per_segment(tmp_path: Path) -> None:
    from src.controller.video_workflow_controller import VideoWorkflowController

    app = SimpleNamespace(job_service=None, output_dir=str(tmp_path / "output"))
    controller = VideoWorkflowController(app_controller=app)
    original = driver_file(tmp_path / "walk.mp4")
    first, second = (
        prepared_record(tmp_path, original, 81),
        prepared_record(tmp_path, original, 17, start=80),
    )
    form = {
        "workflow_id": ANIMATE[0],
        "workflow_version": ANIMATE[1],
        "prompt": "she dances",
        "experimental_opt_in": True,
    }

    def driven(record: dict[str, Any], start: int, frames: int, **seg: Any) -> dict[str, Any]:
        return {
            **_driven(frames, start, prepared_motion_source=record, pose_video_path=str(original)),
            "seed": 5 + start,
            **seg,
        }

    built = controller.build_sequence_job(
        source_image_path=str(_png(tmp_path / "source.png")),
        form_data=form,
        sequence_intent=_intent(driven(first, 0, 81), driven(second, 80, 17, overlap_frames=1)),
    )

    stage = built.njr.workload.config["video_workflow"]
    plan = SequencePlan.from_dict(stage["sequence_metadata"])
    drivers = [segment.driver for segment in plan.segments]
    assert [(d.window_start, d.window_end) for d in drivers if d] == [(0, 81), (80, 97)]
    assert [d.pose_path for d in drivers if d] == [
        first["derived"]["path"],
        second["derived"]["path"],
    ]
    assert all(
        d and d.prepared_motion_source["original"]["sha256"] == _sha(original) for d in drivers
    )
    # The job's own stage config carries segment 0's driver, exactly as a single driven clip does.
    assert stage["pose_video_path"] == first["derived"]["path"]
    assert stage["operator_controls"]["pose_prompt"] == "dancing"

    with pytest.raises(SequencePlanError, match="Sequence cannot carry pose_video_path"):
        controller.build_sequence_job(  # the form itself (the Storyboard editor's path) still carries no driver
            source_image_path=str(tmp_path / "source.png"),
            form_data={**form, "pose_video_path": str(original)},
            sequence_intent=_intent(driven(first, 0, 81)),
        )
    stale = {**second, "derived": {**second["derived"], "frames": 21}}
    with pytest.raises(SequencePlanError, match="segment 1"):
        controller.build_sequence_job(
            source_image_path=str(tmp_path / "source.png"),
            form_data=form,
            sequence_intent=_intent(driven(first, 0, 81), driven(stale, 80, 17)),
        )
