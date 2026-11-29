"""REVIEW-LANES LANES-H: an image's place in its job's stage group, from its own metadata and the job's stages."""

from __future__ import annotations

from src.review.stage_groups import (
    EARLIER,
    FINAL,
    enabled_stage_types,
    group_id,
    job_image_stages,
    member_of,
)

JOB = "job-7f3a"
TWO_STAGES = ("txt2img", "adetailer")


def txt2img(name: str = "20261128-0901_txt2img_photoMomentum_p01v01_ab12cd34") -> dict:
    return {
        "job_id": JOB,
        "stage": "txt2img",
        "stage_manifest": {"stage": "txt2img", "name": name},
        "stage_history": [],
    }


def adetailer(source: dict, name: str = "adetailed") -> dict:
    manifest = source["stage_manifest"]
    return {
        "job_id": JOB,
        "stage": "adetailer",
        "stage_manifest": {"stage": "adetailer", "name": name},
        "stage_history": [
            *source["stage_history"],
            {"stage": manifest["stage"], "name": manifest["name"]},
        ],
    }


def test_a_txt2img_and_adetailer_job_gives_one_group_of_two():
    first = txt2img()
    earlier = member_of(first, TWO_STAGES)
    final = member_of(adetailer(first), TWO_STAGES)

    assert earlier is not None and final is not None
    assert earlier.group == final.group == group_id(JOB, first["stage_manifest"]["name"])
    assert len(earlier.group) == 16 and JOB not in earlier.group
    assert (earlier.order, earlier.of, earlier.role) == (1, 2, EARLIER)
    assert (final.order, final.of, final.role) == (2, 2, FINAL)
    assert final.manifest() == {
        "group": final.group,
        "order": 2,
        "of": 2,
        "role": "final",
        "stage_path": "txt2img+adetailer",
    }


def test_a_single_stage_job_makes_no_group():
    assert member_of(txt2img(), ("txt2img",)) is None


def test_a_pre_name_info_file_groups_by_its_job_too():
    old = txt2img(name="txt2img_20251001_120000_0")  # named before NAME-INFO

    assert member_of(old, TWO_STAGES) is not None
    assert member_of(adetailer(old), TWO_STAGES).group == member_of(old, TWO_STAGES).group


def test_each_picture_of_a_batch_job_is_its_own_group():
    one, two = txt2img("picture-1"), txt2img("picture-2")

    assert (
        member_of(adetailer(one), TWO_STAGES).group != member_of(adetailer(two), TWO_STAGES).group
    )


def test_a_reprocess_job_counts_only_its_own_stages():
    stages = ("img2img", "adetailer")
    img2img = {
        "job_id": JOB,
        "stage": "img2img",
        "stage_manifest": {"stage": "img2img", "name": "reprocessed"},
        "stage_history": [{"stage": "txt2img", "name": "origin"}],
    }

    first = member_of(img2img, stages)
    second = member_of(adetailer(img2img), stages)

    assert first is not None and second is not None and first.group == second.group
    assert (first.order, second.order, second.stage_path) == (1, 2, "img2img+adetailer")


def test_nothing_is_guessed_from_a_chain_that_does_not_match_the_job():
    broken = adetailer(txt2img())
    broken["stage_history"] = [{"stage": "upscale", "name": "x"}]

    assert member_of(broken, TWO_STAGES) is None
    assert member_of({**txt2img(), "job_id": ""}, TWO_STAGES) is None
    assert member_of(txt2img(), ("txt2img", "adetailer", "upscale", "img2img", "txt2img")) is None


def test_the_job_stages_come_from_the_enabled_image_stages_of_the_snapshot():
    snapshot = {
        "normalized_job": {
            "stages": [
                {"stage_type": "txt2img", "enabled": True},
                {"stage_type": "adetailer", "enabled": True},
                {"stage_type": "upscale", "enabled": False},
                {"stage_type": "svd_native", "enabled": True},
            ]
        }
    }

    assert job_image_stages(enabled_stage_types(snapshot)) == TWO_STAGES
