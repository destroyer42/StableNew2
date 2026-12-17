"""LIM-VIDEO: A14B start-and-end 1.1.0 and SVI 1.3.0 accept the full-picture size family.

No GPU, Comfy process, model or network: catalogs, source preparation, warnings, job building and sequence admission
run against temp files.  Old versions stay registered with their two sizes so stored jobs replay unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.controller.ports.default_runtime_ports import DefaultWorkflowRegistryPort
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.policy_warnings import (
    CODE_VIDEO_END_FRAME_CROPPED,
    CODE_VIDEO_EXPERIMENTAL,
    CODE_VIDEO_SOURCE_CROPPED,
    accepted_warning_records,
)
from src.video.sequence_admission import workflow_segment_errors
from src.video.video_backend_types import VideoExecutionRequest
from src.video.video_workflow_batch import BatchSource, VideoWorkflowBatchService
from src.video.video_workflow_njr_builder import VideoWorkflowNjrBuilder
from src.video.wan_helper_loras import accepts_helper_loras
from src.video.workflow_catalog_wan_a14b import (
    WAN_A14B_ASPECT_TARGETS,
    WAN_A14B_FLF_FULL_PICTURE_VERSION,
    WAN_A14B_FLF_ID,
    WAN_A14B_FLF_RUN_SIZES,
    WAN_A14B_FLF_VERSION,
    WAN_A14B_FULL_PICTURE_ID,
    WAN_A14B_VERSION,
    a14b_launch_attention,
)
from src.video.workflow_catalog_wan_a14b_svi import (
    WAN_A14B_SVI_FULL_PICTURE_VERSION,
    WAN_A14B_SVI_ID,
    WAN_A14B_SVI_RUN_SIZES,
    WAN_A14B_SVI_VERSION,
)
from src.video.workflow_compiler import WorkflowCompiler
from src.video.workflow_registry import build_default_workflow_registry, latest_spec_per_workflow
from src.video.workflow_source_preparation import (
    passthrough_declared_workflow_source,
    resolve_declared_target,
)
from src.video.workflow_warnings import (
    CODE_VIDEO_SIZE_NOT_RUN,
    source_size_warning,
    source_size_warning_for_path,
)

REGISTRY = build_default_workflow_registry()
FLF_NEW = (WAN_A14B_FLF_ID, WAN_A14B_FLF_FULL_PICTURE_VERSION)
FLF_OLD = (WAN_A14B_FLF_ID, WAN_A14B_FLF_VERSION)
SVI_NEW = (WAN_A14B_SVI_ID, WAN_A14B_SVI_FULL_PICTURE_VERSION)
SVI_OLD = (WAN_A14B_SVI_ID, WAN_A14B_SVI_VERSION)

SOURCE_TO_SIZE = [
    ((768, 1024), (544, 720)),  # 3:4
    ((1024, 768), (720, 544)),  # 4:3
    ((1024, 1024), (624, 624)),  # square, no longer turned portrait
    ((720, 1280), (480, 832)),
    ((1920, 1080), (832, 480)),
    ((832, 1216), (512, 768)),  # 2:3
    ((1216, 832), (768, 512)),  # 3:2
]


def _spec(identity: tuple[str, str]) -> Any:
    return REGISTRY.get(*identity, allow_experimental=True)


def _policy(identity: tuple[str, str]) -> dict[str, Any]:
    return dict(_spec(identity).backend_defaults["source_preparation"])


def _target(identity: tuple[str, str], width: int, height: int) -> tuple[int, int]:
    target = resolve_declared_target(_policy(identity), width, height)[1]
    return target["width"], target["height"]


def _png(path: Path, size: tuple[int, int], color: str = "navy") -> str:
    Image.new("RGB", size, color).save(path)
    return str(path)


@pytest.fixture
def builder(tmp_path: Path) -> VideoWorkflowNjrBuilder:
    return VideoWorkflowNjrBuilder(
        workflow_registry=DefaultWorkflowRegistryPort(),
        output_dir_provider=lambda: str(tmp_path / "output"),
    )


def _form(identity: tuple[str, str], end: str = "", **extra: Any) -> dict[str, Any]:
    form: dict[str, Any] = {
        "workflow_id": identity[0],
        "workflow_version": identity[1],
        "prompt": "turns toward the camera",
        "seed": "7",
        "frame_count": 49,
        "experimental_opt_in": True,
        **extra,
    }
    if end:
        form["end_anchor_path"] = end
    return form


def _stage(njr: Any) -> dict[str, Any]:
    return thaw_json(next(s for s in njr.stage_chain if s.stage_type == "video_workflow").extra)


# ---- size selection -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("identity", [FLF_NEW, SVI_NEW], ids=["flf_1_1_0", "svi_1_3_0"])
@pytest.mark.parametrize(("source", "expected"), SOURCE_TO_SIZE)
def test_the_new_revisions_choose_the_size_that_crops_least(identity, source, expected) -> None:
    assert _target(identity, *source) == expected


@pytest.mark.parametrize("identity", [FLF_NEW, SVI_NEW], ids=["flf_1_1_0", "svi_1_3_0"])
def test_the_family_is_the_approved_full_picture_one_and_every_size_is_legal(identity) -> None:
    declared = [(i["width"], i["height"]) for i in _policy(identity)["aspect_targets"]]
    approved = [
        (i["width"], i["height"])
        for i in _policy((WAN_A14B_FULL_PICTURE_ID, WAN_A14B_VERSION))["aspect_targets"]
    ]
    assert declared == list(WAN_A14B_ASPECT_TARGETS) == approved
    for width, height in declared:
        assert width % 16 == 0 and height % 16 == 0 and width * height <= 480 * 832


@pytest.mark.parametrize("identity", [FLF_OLD, SVI_OLD], ids=["flf_1_0_0", "svi_1_0_0"])
def test_the_old_versions_keep_their_two_sizes_and_declare_no_run_sizes(identity) -> None:
    assert "aspect_targets" not in _policy(identity) and "run_sizes" not in _policy(identity)
    assert _target(identity, 1024, 1024) == (480, 832)  # a square source still becomes portrait
    assert _target(identity, 768, 1024) == (480, 832)
    assert _target(identity, 1024, 768) == (832, 480)


def test_the_approved_full_picture_workflow_is_untouched() -> None:
    approved = _spec((WAN_A14B_FULL_PICTURE_ID, WAN_A14B_VERSION))
    assert "run_sizes" not in approved.backend_defaults["source_preparation"]
    assert not approved.is_experimental


# ---- same graph, files and policies; still experimental ------------------------------------------------------


def test_flf_1_1_0_differs_from_1_0_0_only_in_sizes_and_wording() -> None:
    old, new = _spec(FLF_OLD), _spec(FLF_NEW)
    assert new.is_experimental and old.is_experimental
    assert new.backend_defaults["prompt_template"] == old.backend_defaults["prompt_template"]
    assert new.dependency_specs == old.dependency_specs
    assert new.input_bindings == old.input_bindings
    for key in (
        "frame_count_policy",
        "runtime_policy",
        "resource_readiness",
        "history_timeout_seconds",
    ):
        assert new.backend_defaults[key] == old.backend_defaults[key]
    assert a14b_launch_attention(new) == a14b_launch_attention(old) == "baseline"
    assert accepts_helper_loras(new) and accepts_helper_loras(old)
    assert _policy(FLF_NEW)["run_sizes"] == [
        {"width": w, "height": h} for w, h in WAN_A14B_FLF_RUN_SIZES
    ]


def test_svi_1_3_0_is_1_0_0s_recipe_with_the_new_sizes() -> None:
    old, new = _spec(SVI_OLD), _spec(SVI_NEW)
    assert new.is_experimental
    assert new.backend_defaults["prompt_template"] == old.backend_defaults["prompt_template"]
    assert new.dependency_specs == old.dependency_specs
    assert new.input_bindings == old.input_bindings
    assert new.backend_defaults["frame_count_policy"] == old.backend_defaults["frame_count_policy"]
    assert _policy(SVI_NEW)["run_sizes"] == [
        {"width": w, "height": h} for w, h in WAN_A14B_SVI_RUN_SIZES
    ]


def test_the_picker_offers_the_new_revisions_as_the_newest_and_old_ones_stay_registered() -> None:
    latest = {
        s.workflow_id: s.workflow_version
        for s in latest_spec_per_workflow(REGISTRY.list_offerable_specs("comfy"))
    }
    # LIMITS-VIDEO's longer-length revisions of the full-picture ones are now the newest.
    # COMFY-0482-PICKER: the picker offers the 0.48.2 copies of those (FLF 1.3.0 of 1.2.0, SVI 1.5.0 of 1.4.0).
    assert latest[WAN_A14B_FLF_ID] == "1.3.0"
    assert latest[WAN_A14B_SVI_ID] == "1.5.0"
    assert "1.2.0" in REGISTRY.list_versions(WAN_A14B_FLF_ID)
    assert "1.4.0" in REGISTRY.list_versions(WAN_A14B_SVI_ID)
    assert WAN_A14B_FLF_FULL_PICTURE_VERSION in REGISTRY.list_versions(WAN_A14B_FLF_ID)
    assert WAN_A14B_SVI_FULL_PICTURE_VERSION in REGISTRY.list_versions(WAN_A14B_SVI_ID)
    assert "1.0.0" in REGISTRY.list_versions(WAN_A14B_FLF_ID)
    assert {"1.0.0", "1.1.0", "1.2.0"} <= set(REGISTRY.list_versions(WAN_A14B_SVI_ID))


# ---- warn, don't block ---------------------------------------------------------------------------------------


def test_a_size_not_yet_run_warns_with_the_figure() -> None:
    warning = source_size_warning(_spec(FLF_NEW), 1024, 1024)
    assert warning is not None and warning.code == CODE_VIDEO_SIZE_NOT_RUN
    assert "624x624" in warning.title
    assert (
        "389,376 pixels" in warning.why
        and "98%" in warning.why
        and "480x832, 832x480" in warning.why
    )
    assert "10.2 GB" in warning.why
    assert "runs it anyway" in warning.fix
    assert warning.subject == "wan22_i2v_a14b_flf_v1@1.1.0"


def test_a_size_already_run_does_not_warn_and_svi_has_only_one_run_size() -> None:
    assert source_size_warning(_spec(FLF_NEW), 720, 1280) is None  # 480x832
    assert source_size_warning(_spec(FLF_NEW), 1920, 1080) is None  # 832x480
    assert source_size_warning(_spec(SVI_NEW), 720, 1280) is None
    svi = source_size_warning(_spec(SVI_NEW), 1920, 1080)  # 832x480 has not been run with SVI
    assert svi is not None and "832x480" in svi.title and "480x832 only" in svi.why


@pytest.mark.parametrize(
    "identity", [FLF_OLD, SVI_OLD, (WAN_A14B_FULL_PICTURE_ID, WAN_A14B_VERSION)]
)
def test_workflows_without_run_sizes_never_warn(identity) -> None:
    assert source_size_warning(_spec(identity), 1024, 1024) is None


def test_the_warning_from_a_path_reads_the_header_and_survives_a_bad_file(tmp_path: Path) -> None:
    square = _png(tmp_path / "square.png", (1024, 1024))
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    policy, subject = _policy(FLF_NEW), "wan22_i2v_a14b_flf_v1@1.1.0"
    assert source_size_warning_for_path(policy, subject, square) is not None
    assert source_size_warning_for_path(policy, subject, str(broken)) is None
    assert source_size_warning_for_path(policy, subject, "") is None
    assert source_size_warning_for_path(None, subject, square) is None


def test_a_flf_job_at_an_unrun_size_is_built_and_records_the_warning(builder, tmp_path) -> None:
    start = _png(tmp_path / "start.png", (1024, 1024))
    end = _png(tmp_path / "end.png", (1024, 1024), "maroon")
    form = _form(FLF_NEW, end)

    built = builder.build_job(form, builder.freeze_inputs(start, form))

    assert built.source_preparation["target_dimensions"] == {"width": 624, "height": 624}
    stage = _stage(built.njr)
    assert Image.open(stage["end_anchor_path"]).size == (
        624,
        624,
    )  # the end image follows the start's size
    codes = [item["code"] for item in accepted_warning_records(built.njr.extra_metadata)]
    assert sorted(codes) == sorted([CODE_VIDEO_EXPERIMENTAL, CODE_VIDEO_SIZE_NOT_RUN])


def test_a_flf_job_at_a_run_size_records_no_size_warning(builder, tmp_path) -> None:
    start = _png(tmp_path / "start.png", (480, 832))
    end = _png(tmp_path / "end.png", (480, 832), "maroon")
    form = _form(FLF_NEW, end)

    built = builder.build_job(form, builder.freeze_inputs(start, form))

    codes = [item["code"] for item in accepted_warning_records(built.njr.extra_metadata)]
    assert codes == [CODE_VIDEO_EXPERIMENTAL]


def test_an_svi_single_clip_at_an_unrun_size_is_built_and_warns(builder, tmp_path) -> None:
    start = _png(tmp_path / "start.png", (1024, 768))
    form = _form(SVI_NEW)

    built = builder.build_job(form, builder.freeze_inputs(start, form))

    assert built.source_preparation["target_dimensions"] == {"width": 720, "height": 544}
    codes = [item["code"] for item in accepted_warning_records(built.njr.extra_metadata)]
    assert CODE_VIDEO_SIZE_NOT_RUN in codes and CODE_VIDEO_SOURCE_CROPPED not in codes


def test_the_crop_warning_still_applies_at_the_new_sizes(builder, tmp_path) -> None:
    start = _png(tmp_path / "tall.png", (500, 1500))  # fits no size within 5 %
    end = _png(tmp_path / "wide.png", (1280, 720), "maroon")
    form = _form(FLF_NEW, end)

    built = builder.build_job(form, builder.freeze_inputs(start, form))

    codes = [item["code"] for item in accepted_warning_records(built.njr.extra_metadata)]
    assert CODE_VIDEO_SOURCE_CROPPED in codes and CODE_VIDEO_END_FRAME_CROPPED in codes
    # The tall source picks 480x832 and the wide end follows it: a size already run, so no size warning.
    assert CODE_VIDEO_SIZE_NOT_RUN not in codes
    assert built.source_preparation["target_dimensions"] == {"width": 480, "height": 832}


def test_a_batch_preview_names_the_unrun_size_once(builder, tmp_path) -> None:
    service = VideoWorkflowBatchService(builder)
    sources = [
        BatchSource(_png(tmp_path / "a.png", (1024, 1024))),
        BatchSource(_png(tmp_path / "b.png", (1000, 1000))),
        BatchSource(_png(tmp_path / "c.png", (720, 1280))),
    ]

    assessment = service.assess(_form(SVI_NEW), sources)

    lines = [text for text in assessment.warnings if "has not been run" in text]
    assert len(lines) == 1 and "Sources 1, 2" in lines[0] and assessment.eligible


# ---- stored jobs replay unchanged ---------------------------------------------------------------------------


def test_a_job_frozen_at_the_old_version_replays_at_its_frozen_size(builder, tmp_path) -> None:
    start = _png(tmp_path / "start.png", (1024, 1024))
    end = _png(tmp_path / "end.png", (1024, 1024), "maroon")
    form = _form(FLF_OLD, end)
    built = builder.build_job(form, builder.freeze_inputs(start, form))
    stage = _stage(built.njr)
    assert stage["workflow_version"] == "1.0.0"
    assert stage["source_preparation"]["target_dimensions"] == {"width": 480, "height": 832}
    codes = [item["code"] for item in accepted_warning_records(built.njr.extra_metadata)]
    assert CODE_VIDEO_SIZE_NOT_RUN not in codes

    # Replay resolves the spec from the stored identity: still 1.0.0, still the frozen size, the same graph.
    spec = REGISTRY.get(stage["workflow_id"], stage["workflow_version"], allow_experimental=True)
    request = VideoExecutionRequest(
        backend_id="comfy",
        stage_name="video_workflow",
        stage_config=stage,
        output_dir=tmp_path,
        input_image_path=Path(stage["source_preparation"]["prepared_image_path"]),
        end_anchor_path=Path(stage["end_anchor_path"]),
        prompt="p",
        negative_prompt="n",
        job_id="job",
    )
    prompt = WorkflowCompiler().compile(spec, request).backend_payload["prompt"]
    assert (prompt["10"]["inputs"]["width"], prompt["10"]["inputs"]["height"]) == (480, 832)
    assert spec.pinned_revision == "catalog:wan22_i2v_a14b_flf_v1@1.0.0"


def test_the_old_spec_digests_are_pinned_elsewhere_and_the_new_ones_register_beside_them() -> None:
    # tests/video/test_pr_vid_196_readiness_and_guidance.py pins every published spec's digest; this checks the
    # revisions this change adds really are additions (same ids, new versions), not replacements.
    assert REGISTRY.list_versions(WAN_A14B_FLF_ID) == [
        "1.0.0",
        "1.1.0",
        "1.2.0",
        "1.3.0",
    ]  # 1.3.0: VIDEO-01
    assert REGISTRY.list_versions(WAN_A14B_SVI_ID) == [
        "1.0.0",
        "1.1.0",
        "1.2.0",
        "1.3.0",
        "1.4.0",
        "1.5.0",  # VIDEO-01
    ]


# ---- real blocks that stay -----------------------------------------------------------------------------------


def test_flf_still_needs_an_end_image_and_the_jobs_own_opt_in(builder, tmp_path) -> None:
    ok, reason = builder.validate_form_data(_form(FLF_NEW, ""))
    assert not ok and "end anchor image" in reason
    end = _png(tmp_path / "e.png", (64, 64))
    ok, reason = builder.validate_form_data(_form(FLF_NEW, end, experimental_opt_in=False))
    assert not ok and "experimental" in reason
    ok, reason = builder.validate_form_data(_form(SVI_NEW, experimental_opt_in=False))
    assert not ok and "experimental" in reason


def test_a_missing_start_picture_still_refuses(builder, tmp_path) -> None:
    end = _png(tmp_path / "e.png", (64, 64))
    with pytest.raises(ValueError):
        builder.freeze_inputs(str(tmp_path / "missing.png"), _form(FLF_NEW, end))


def _segment_errors(spec, base, size):
    return workflow_segment_errors(spec, base, 17, 16, experimental_opt_in=True, target_size=size)


def test_a_sequence_segment_must_be_able_to_make_the_plans_size() -> None:
    svi_new, svi_old, full = (
        _spec(SVI_NEW),
        _spec(SVI_OLD),
        _spec((WAN_A14B_FULL_PICTURE_ID, "1.1.0")),
    )
    assert _segment_errors(svi_new, svi_new, (624, 624)) == []
    assert _segment_errors(svi_new, full, (544, 720)) == []
    refused = _segment_errors(svi_old, full, (624, 624))  # the old SVI only makes 480x832 / 832x480
    assert refused and "same frame size" in refused[0]
    assert _segment_errors(svi_old, svi_old, (480, 832)) == []
    outside = _segment_errors(svi_new, svi_new, (700, 700))  # not in the family
    assert outside and "same frame size" in outside[0]


def test_a_sequence_still_refuses_an_experimental_segment_without_the_opt_in() -> None:
    svi_new = _spec(SVI_NEW)
    errors = workflow_segment_errors(
        svi_new, svi_new, 17, 16, experimental_opt_in=False, target_size=(624, 624)
    )
    assert errors and "opted in" in errors[0]


def test_a_sequence_still_cannot_carry_an_end_image() -> None:
    flf = _spec(FLF_NEW)
    errors = _segment_errors(flf, flf, (624, 624))
    assert errors and "end_anchor" in " ".join(errors)


def test_a_handoff_frame_is_used_exactly_or_refused_never_resized(tmp_path: Path) -> None:
    ok = Path(_png(tmp_path / "ok.png", (624, 624)))
    record = passthrough_declared_workflow_source(source_path=ok, policy=_policy(SVI_NEW))
    assert record.target_dimensions == {"width": 624, "height": 624}
    odd = Path(_png(tmp_path / "odd.png", (600, 600)))
    with pytest.raises(ValueError, match="never resized"):
        passthrough_declared_workflow_source(source_path=odd, policy=_policy(SVI_NEW))
    # A square frame is no longer 480x832 for the new revision, but still is for the old one.
    with pytest.raises(ValueError, match="never resized"):
        passthrough_declared_workflow_source(source_path=ok, policy=_policy(SVI_OLD))


# ---- the physical harness's planning half (no GPU, no preflight) --------------------------------------------


def _cases_file(tmp_path: Path, expect_square: tuple[int, int] = (624, 624)) -> Path:
    rows = []
    for name, size, expect in (
        ("sq", (1024, 1024), expect_square),
        ("tall", (768, 1024), (544, 720)),
    ):
        rows.append(
            {
                "case_id": name,
                "start": Path(_png(tmp_path / f"{name}_s.png", size)).name,
                "end": Path(_png(tmp_path / f"{name}_e.png", size, "maroon")).name,
                "prompt": "she turns",
                "expect": list(expect),
            }
        )
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"cases": rows}), encoding="utf-8")
    return path


def test_the_harness_plans_flf_then_svi_with_the_sizes_each_chooses(tmp_path: Path) -> None:
    from tools.acceptance.lim_video_acceptance import load_cases, plan_jobs

    jobs = plan_jobs(load_cases(_cases_file(tmp_path)))

    assert [job["label"] for job in jobs] == ["F1", "F2", "S1", "S2"]
    assert [job["workflow_id"] for job in jobs] == [WAN_A14B_FLF_ID] * 2 + [WAN_A14B_SVI_ID] * 2
    assert [job["chosen"] for job in jobs] == [[624, 624], [544, 720]] * 2
    assert all(job["size_matches_expect"] and job["frames"] == 81 for job in jobs)
    assert jobs[0]["end"] and jobs[2]["end"] is None
    assert len({job["seed"] for job in jobs}) == 4


def test_the_harness_dry_run_prints_the_plan_and_refuses_a_wrong_expectation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from tools.acceptance.lim_video_acceptance import main

    assert main([str(_cases_file(tmp_path)), "--dry"]) == 0
    assert main([str(_cases_file(tmp_path, expect_square=(480, 832))), "--dry"]) == 1
    assert "differs from its 'expect'" in capsys.readouterr().out


def test_the_harness_refuses_missing_pictures(tmp_path: Path) -> None:
    from tools.acceptance.lim_video_acceptance import load_cases

    path = tmp_path / "cases.json"
    path.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case_id": "a",
                        "start": "no.png",
                        "end": "no.png",
                        "prompt": "p",
                        "expect": [1, 1],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="does not exist"):
        load_cases(path)
