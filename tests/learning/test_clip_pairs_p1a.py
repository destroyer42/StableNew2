"""LEARN-PAIR P1a: the picture-to-clip join over synthetic NJR snapshots (hermetic: dictionaries, no database, no file)."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

import pytest

from src.learning import clip_pairs as cp
from src.learning.clip_pairs import ClipPair, PictureFile, join_clip
from src.learning.framing_rules import orientation_of, picture_kind

SHA_A = "a" * 64
SHA_B = "b" * 64
SECRET_WORDS = ("zebrafish", "quillbeard", "marmalade")
PROMPT = "closeup of one woman, zebrafish quillbeard, indoors, bedroom"
WORKFLOW = "wan22_i2v_a14b_4step_v1"


def picture_job(
    job_id: str,
    prompt: str = "",
    *,
    parent: str = "",
    inputs: tuple[str, ...] = (),
    img2img: str = "",
    size: tuple[int, int] = (832, 1216),
    pack: bool = False,
) -> dict[str, Any]:
    source: dict[str, Any] = {"kind": "prompt_pack" if pack else "review_tab"}
    if pack:
        source.update({"id": "pack-1", "display_name": "Pack One", "row_index": 3})
    if parent:
        source["parent_job_id"] = parent
    return {
        "normalized_job": {
            "job_id": job_id,
            "source": source,
            "stages": [{"stage_type": "txt2img" if prompt else "img2img", "enabled": True}],
            "provenance": {
                "txt2img_prompt_info": {
                    "final_prompt": prompt,
                    "final_negative_prompt": "close-up",
                },
                "img2img_prompt_info": {"final_prompt": img2img},
                "metadata": {},
            },
            "workload": {
                "input_image_paths": list(inputs),
                "config": {
                    "width": size[0],
                    "height": size[1],
                    "model": "Folder\\Alpha.safetensors",
                },
            },
        }
    }


def clip_job(
    *,
    picture: str = "pics/original.png",
    identity: Mapping[str, Any] | None = None,
    reference_sha: str = "",
    batch: bool = False,
    workflow: str = WORKFLOW,
    extra: Mapping[str, Any] | None = None,
    video_extra: Mapping[str, Any] | None = None,
    source_kind: str = "video_workflow",
    stages: tuple[str, ...] = ("video_workflow",),
    config_extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    video: dict[str, Any] = {
        "workflow_id": workflow,
        "workflow_version": "1.0.0",
        "frame_count": 81,
        "fps": 16,
        "approximate_seconds": 5.0,
        "motion_intent": {
            "schema": "stablenew.motion_intent.v1",
            "intent": "preset",
            "preset": {"id": "gentle", "version": 2, "modified": False},
            "motion_phrase": "marmalade swirls",
        },
        "helper_loras": [{"helper": "detail_helper", "high": 0.5, "low": 0.5}],
        **(video_extra or {}),
    }
    if identity is not None:
        video["source_identity"] = dict(identity)
    metadata: dict[str, Any] = {"video_workflow": video, **(extra or {})}
    if batch:
        metadata["batch"] = {"schema": "stablenew.batch.v1", "batch_id": "b-1"}
    config: dict[str, Any] = {
        "video_workflow": {
            "workflow_id": workflow,
            "source_preparation": {"original_source_path": picture},
            **(config_extra or {}),
        }
    }
    if reference_sha:
        config["video_workflow"]["reference_identity"] = {
            "original_path": picture,
            "original_sha256": reference_sha,
        }
    return {
        "normalized_job": {
            "job_id": "clip-1",
            "source": {"kind": source_kind},
            "stages": [{"stage_type": name, "enabled": True} for name in stages],
            "provenance": {"metadata": metadata},
            "workload": {"input_image_paths": ["prepared/copy.png"], "config": config},
        }
    }


class Sources:
    def __init__(
        self,
        jobs: Mapping[str, Any] | None = None,
        files: Mapping[str, PictureFile] | None = None,
        digests: Mapping[str, str] | None = None,
    ) -> None:
        self.jobs = dict(jobs or {})
        self.files = dict(files or {})
        self.digests = dict(digests or {})
        self.asked: list[str] = []

    def snapshot(self, job_id: str):
        self.asked.append(job_id)
        return self.jobs.get(job_id)

    def picture_file(self, path: str) -> PictureFile:
        return self.files.get(path, PictureFile())

    def job_of_digest(self, sha256: str) -> str:
        return self.digests.get(sha256, "")


def recorded(job_id: str, sha: str = SHA_A) -> PictureFile:
    return PictureFile(exists=True, sha256=sha, job_id=job_id, recorded=True)


def without_picture() -> dict[str, Any]:
    clip = clip_job(picture="")
    clip["normalized_job"]["workload"]["input_image_paths"] = []
    return clip


TXT2IMG = picture_job("t2i-1", PROMPT, pack=True)


# -- every join method ------------------------------------------------------------------------------------------------


def test_lineage_when_the_clip_names_its_pictures_job() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "t2i-1"})

    pair = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}))

    assert (pair.method, pair.verified, pair.hops, pair.origin) == ("lineage", True, 1, "txt2img")
    assert (pair.picture_job_id, pair.ancestor_job_id) == ("t2i-1", "t2i-1")
    assert pair.picture is not None and pair.picture.label == "close_up / single / portrait"
    assert pair.model_name == "Alpha" and pair.pack_row == "pack-1#3"
    assert pair.teaches and pair.picture_key == SHA_A


def test_batch_member_joins_by_the_owners_decision_row_for_the_picture_bytes() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A}, batch=True)

    pair = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}, digests={SHA_A: "t2i-1"}))

    assert (pair.method, pair.verified, pair.kind) == ("batch", True, "batch_member")


def test_batch_member_joins_by_the_unchanged_file_when_no_decision_names_it() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A}, batch=True)
    sources = Sources({"t2i-1": TXT2IMG}, files={"pics/original.png": recorded("t2i-1")})

    pair = join_clip("clip-1", clip, sources)

    assert (pair.method, pair.verified) == ("batch", True)


def test_hash_for_a_single_clip_that_recorded_the_pictures_bytes() -> None:
    clip = clip_job(reference_sha=SHA_A)
    sources = Sources({"t2i-1": TXT2IMG}, files={"pics/original.png": recorded("t2i-1")})

    pair = join_clip("clip-1", clip, sources)

    assert (pair.method, pair.verified, pair.kind) == ("hash", True, "single")


def test_phone_handoff_artifact_id_is_the_pictures_hash() -> None:
    clip = clip_job(identity={"source_artifact_id": f"sha256:{SHA_A}"})

    pair = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}, digests={SHA_A: "t2i-1"}))

    assert (pair.method, pair.picture_sha256) == ("hash", SHA_A)


def test_path_only_is_joined_but_unverified() -> None:
    sources = Sources({"t2i-1": TXT2IMG}, files={"pics/original.png": recorded("t2i-1", SHA_B)})

    pair = join_clip("clip-1", clip_job(), sources)

    assert (pair.method, pair.verified, pair.picture_sha256) == ("path", False, SHA_B)
    assert not pair.teaches


# -- unjoined, one reason each ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("clip", "files", "jobs", "reason"),
    [
        pytest.param(without_picture(), {}, {}, cp.REASON_IDENTITY, id="no-path-no-identity"),
        pytest.param(clip_job(), {}, {}, cp.REASON_MISSING, id="path-only-file-gone"),
        pytest.param(
            clip_job(reference_sha=SHA_A), {}, {}, cp.REASON_MISSING, id="archived-after-the-clip"
        ),
        pytest.param(
            clip_job(reference_sha=SHA_A),
            {"pics/original.png": recorded("t2i-1", SHA_B)},
            {},
            cp.REASON_CHANGED,
            id="bytes-changed",
        ),
        pytest.param(
            clip_job(),
            {"pics/original.png": PictureFile(exists=True, sha256=SHA_A)},
            {},
            cp.REASON_UNRECORDED,
            id="no-stablenew-record",
        ),
        pytest.param(
            clip_job(identity={"original_sha256": SHA_A, "source_job_id": "gone"}),
            {},
            {},
            cp.REASON_JOB_NOT_FOUND,
            id="job-not-in-repository",
        ),
        pytest.param(
            clip_job(identity={"original_sha256": SHA_A, "source_job_id": "bad"}),
            {},
            {"bad": {}},
            cp.REASON_UNREADABLE,
            id="damaged-snapshot",
        ),
        pytest.param(
            clip_job(identity={"original_sha256": SHA_A, "source_job_id": "rework"}),
            {},
            {"rework": picture_job("rework")},
            cp.REASON_NO_PROMPT,
            id="no-prompt-anywhere",
        ),
    ],
)
def test_every_unjoined_reason(clip, files, jobs, reason) -> None:
    pair = join_clip("clip-1", clip, Sources(jobs, files))

    assert not pair.joined and pair.reason == reason
    assert pair.method == "" and not pair.teaches
    assert pair.workflow_id == WORKFLOW  # an unjoined clip is still counted by workflow


@pytest.mark.parametrize(
    "case",
    [
        {"extra": {"continue_handoff": {"from": "x"}}},
        {"video_extra": {"sequence": {"segments": 3}}},
        {"config_extra": {"sequence_metadata": {"storyboard": True}}},
        {"stages": ("movie",)},
    ],
    ids=["continuation", "sequence", "storyboard", "movie"],
)
def test_clips_that_do_not_come_from_one_still_picture(case) -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "t2i-1"}, **case)

    pair = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}))

    assert pair.reason == cp.REASON_NOT_STILL and not pair.joined


def test_clip_kinds_that_still_join_but_do_not_teach() -> None:
    identity = {"original_sha256": SHA_A, "source_job_id": "t2i-1"}
    sources = Sources({"t2i-1": TXT2IMG})
    driving = join_clip(
        "c", clip_job(identity=identity, video_extra={"pose_video": {"sha256": SHA_B}}), sources
    )
    svd = join_clip("c", clip_job(identity=identity, stages=("svd_native",), workflow=""), sources)
    rerun = join_clip("c", clip_job(identity=identity, source_kind="history_replay"), sources)

    assert (driving.kind, driving.joined, driving.teaches) == ("driving", True, False)
    assert (svd.kind, svd.joined, svd.teaches, svd.workflow_id) == (
        "svd",
        True,
        False,
        "svd_native",
    )
    assert (rerun.kind, rerun.teaches) == ("rerun", True)


# -- the hop limit and re-work chains -------------------------------------------------------------------------------------


def chain(length: int) -> dict[str, Any]:
    """rework-1 -> ... -> txt2img, ``length`` jobs in all: the first is the clip's picture job (hop 1)."""

    jobs = {f"j{n}": picture_job(f"j{n}", parent=f"j{n + 1}") for n in range(1, length)}
    jobs[f"j{length}"] = picture_job(f"j{length}", PROMPT)
    return jobs


def test_a_reworked_picture_reaches_its_txt2img_job_within_four_hops() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "j1"})

    near = join_clip("clip-1", clip, Sources(chain(3)))
    edge = join_clip("clip-1", clip, Sources(chain(4)))

    assert (near.hops, near.ancestor_job_id, near.picture_job_id) == (3, "j3", "j1")
    assert (edge.hops, edge.ancestor_job_id) == (4, "j4")


def test_the_walk_stops_after_four_hops() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "j1"})
    sources = Sources(chain(5))

    pair = join_clip("clip-1", clip, sources)

    assert pair.reason == cp.REASON_NO_PROMPT
    assert "j5" not in sources.asked and sources.asked == ["j1", "j2", "j3", "j4"]


def test_a_rework_reaches_its_parent_through_the_input_picture_file() -> None:
    rework = picture_job("rework", inputs=("pics/input.png",))
    sources = Sources(
        {"rework": rework, "t2i-1": TXT2IMG}, files={"pics/input.png": recorded("t2i-1")}
    )
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "rework"})

    pair = join_clip("clip-1", clip, sources)

    assert (pair.hops, pair.ancestor_job_id, pair.picture_job_id) == (2, "t2i-1", "rework")


def test_a_cycle_in_the_lineage_ends_without_looping() -> None:
    jobs = {"a": picture_job("a", parent="b"), "b": picture_job("b", parent="a")}
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "a"})

    assert join_clip("clip-1", clip, Sources(jobs)).reason == cp.REASON_NO_PROMPT


def test_txt2img_is_preferred_over_an_img2img_prompt_and_the_latter_is_labelled() -> None:
    rework = picture_job("rework", img2img="a second pass prompt", parent="t2i-1")
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "rework"})

    preferred = join_clip("clip-1", clip, Sources({"rework": rework, "t2i-1": TXT2IMG}))
    only = join_clip("clip-1", clip, Sources({"rework": rework}))

    assert (preferred.origin, preferred.ancestor_job_id) == ("txt2img", "t2i-1")
    assert (only.origin, only.ancestor_job_id, only.joined) == ("img2img", "rework", True)


# -- the recipe fields and the privacy rule ---------------------------------------------------------------------------------


def test_the_recipe_is_read_from_the_frozen_clip_without_copying_the_words() -> None:
    clip = clip_job(
        identity={"original_sha256": SHA_A, "source_job_id": "t2i-1"},
        video_extra={"recipe": {"id": "recipe-1", "revision": 4, "edited": []}},
    )

    pair = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}))

    assert (pair.preset_id, pair.preset_version, pair.preset_modified) == ("gentle", 2, False)
    assert (pair.has_motion_record, pair.has_motion_words) == (True, True)
    assert (pair.recipe_id, pair.recipe_revision) == ("recipe-1", 4)
    assert (pair.frame_count, pair.fps, pair.seconds) == (81, 16, 5.0)
    assert pair.helper_ids == ("detail_helper",)


def test_an_older_clip_without_a_motion_record_says_so() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "t2i-1"})
    del clip["normalized_job"]["provenance"]["metadata"]["video_workflow"]["motion_intent"]

    pair = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}))

    assert (pair.has_motion_record, pair.has_motion_words, pair.preset_id) == (False, False, "")


def test_no_prompt_text_is_on_a_pair() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "t2i-1"})
    pair = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}))

    text = repr(dataclasses.asdict(pair)).lower()
    assert not any(word in text for word in (*SECRET_WORDS, "woman", "bedroom"))


# -- the framing rules ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("prompt", "framing"),
    [
        ("1girl, full body, standing", "full_body"),
        ("(close-up:1.3), portrait of a man", "close_up"),
        ("upper body, smiling", "upper_body"),
        ("cropped, hands only", "partial"),
        ("no humans, scenery", "no_subject"),
        ("full body, close-up", "unknown"),  # two classes: never a guess
        ("a quiet street", "unknown"),
        ("", "unknown"),
    ],
)
def test_framing_takes_a_value_only_when_exactly_one_class_has_a_cue(prompt, framing) -> None:
    assert picture_kind(prompt).framing == framing


def test_lora_tags_and_weights_are_stripped_before_matching() -> None:
    assert picture_kind("<lora:closeup_helper:0.8>, 1girl, full body").framing == "full_body"


@pytest.mark.parametrize(
    ("prompt", "viewpoint", "scene"),
    [
        ("from behind, indoors", "back", "indoor"),
        ("side view, beach", "side", "outdoor"),
        ("from above, from below", "unknown", "unknown"),
        ("bedroom, forest", "unknown", "unknown"),
    ],
)
def test_viewpoint_and_scene_follow_the_same_rule(prompt, viewpoint, scene) -> None:
    kind = picture_kind(prompt)
    assert (kind.viewpoint, kind.scene) == (viewpoint, scene)


@pytest.mark.parametrize(
    ("size", "orientation"),
    [
        ((832, 1216), "portrait"),
        ((1216, 832), "landscape"),
        ((1024, 1024), "square"),
        ((1024, 1000), "square"),
        ((0, 5), "unknown"),
    ],
)
def test_orientation_is_measured_from_width_and_height(size, orientation) -> None:
    assert orientation_of(*size) == orientation


def test_the_negative_prompt_is_never_read() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "t2i-1"})
    job = picture_job("t2i-1", "one woman, full body", pack=True)
    assert (
        job["normalized_job"]["provenance"]["txt2img_prompt_info"]["final_negative_prompt"]
        == "close-up"
    )

    pair = join_clip("clip-1", clip, Sources({"t2i-1": job}))

    assert pair.picture is not None and pair.picture.framing == "full_body"
    assert "negative" not in picture_kind.__code__.co_varnames


def test_subject_count_uses_the_existing_classifier() -> None:
    assert picture_kind("1girl, solo").subject_count == "single"
    assert picture_kind("two women, group").subject_count == "multiple"
    assert picture_kind("a mountain").subject_count == "unknown"


def test_the_pair_is_deterministic() -> None:
    clip = clip_job(identity={"original_sha256": SHA_A, "source_job_id": "t2i-1"})

    first = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}))
    second = join_clip("clip-1", clip, Sources({"t2i-1": TXT2IMG}))

    assert first == second and isinstance(first, ClipPair)
