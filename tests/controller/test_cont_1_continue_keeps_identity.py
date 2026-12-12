"""CONT-1: continuing a clip keeps what made it that clip (facade and phone compile).

The scene prompt, with only the motion words replaced; the clip's own helper LoRAs, negative prompt and length; and the
same again on a continuation of a continuation. The real builder, registry, Storyboard service and tree store over the
PR-VID-STORY-380 job fakes. No GPU, Comfy, FFmpeg or network.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.site_phone_continue import compile_continuation
from src.app.site_phone_video import gateway_make_video
from src.controller.continue_clip import continue_clip, inspect_continuation
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.pipeline.njr_core_v26 import thaw_json
from src.queue.job_model import JobStatus
from src.utils.image_metadata import build_contract_kv, write_png_metadata
from src.video.motion_intent import MOTION_INTENT_FIELD, compose_prompt, motion_intent_record
from src.video.sequence_ledger import sha256_of
from src.video.storyboard_tree_store import StoryboardTreeStore
from src.video.wan_helper_loras import HELPER_LORAS_KEY, resolve_helper_loras
from src.video.workflow_catalog_wan_a14b import WAN_A14B_ID
from tests.helpers.storyboard_380 import (
    REG,
    TI2V_ENCODED_VERSION,
    TI2V_ID,
    FakeRepository,
    a14b_settings,
    builder,
    finish_take,
    frames_out_job,
    png,
    refused_job,
    unsmoothed_mp4,
)

SCENE = "a person in a blue coat stands in a park, soft daylight"
MOTION = "slowly raises one hand"
NEGATIVE = "blurry, watermark, extra fingers"
HELPERS = [{"helper": "dr34ml4y-i2v-v2", "high": 0.6, "low": 0.4}]


class _Repository(FakeRepository):
    def list_recent_jobs(self, *, limit: int = 50, statuses: Any = None) -> list[Any]:
        return [
            SimpleNamespace(job_id=job.job_id, result=job.result)
            for job in reversed(list(self.jobs.values()))
            if not statuses or job.status in statuses
        ][:limit]


def _source_form(**overrides: Any) -> dict[str, Any]:
    """A finished clip as Make Video queues it: a scene composed with motion words, its own negative and helpers."""

    form = a14b_settings(
        prompt=compose_prompt(SCENE, MOTION),
        negative_prompt=NEGATIVE,
        frame_count=121,
    )
    form[MOTION_INTENT_FIELD] = motion_intent_record(
        intent="animate",
        preset=None,
        preset_modified=False,
        motion_phrase=MOTION,
        duration=None,
        basis={},
    )
    form[HELPER_LORAS_KEY] = HELPERS
    form.update(overrides)
    return form


def _setup(tmp_path: Path, form: Mapping[str, Any] | None = None, count: int = 121) -> Any:
    source, job_id, _frames = frames_out_job(
        tmp_path, count=count, form=form if form is not None else _source_form()
    )
    repository = _Repository(jobs=dict(source.jobs), files=dict(source.files))
    queued: list[Any] = []

    def admit(njrs: list[Any], *_policy: Any) -> list[str]:
        queued.extend(njrs)
        return [repository.add(njr, status=JobStatus.QUEUED) for njr in njrs]

    service = StoryboardSubmissionService(
        njr_builder=builder(tmp_path),
        workflow_registry=REG,
        job_service=lambda: SimpleNamespace(submit_njrs=admit),
        repository=lambda: repository,
        store=StoryboardTreeStore(tmp_path / "trees"),
        output_root=lambda: str(tmp_path),
        draw_seed=lambda: 4242,
    )
    return SimpleNamespace(
        service=service,
        repository=repository,
        job_id=job_id,
        clip=unsmoothed_mp4(source, job_id),
        admit=admit,
        queued=queued,
        tmp=tmp_path,
    )


def _swap(value: Any, old: str, new: str) -> Any:
    if isinstance(value, dict):
        return {key: _swap(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [_swap(item, old, new) for item in value]
    return new if value == old else value


def _stage(njr: Any) -> dict[str, Any]:
    return dict(thaw_json(njr.stage_chain[0].extra))


def _segment(njr: Any) -> dict[str, Any]:
    return dict(_stage(njr)["sequence_metadata"]["segments"][-1])


def _compile(env: Any, job_id: str, words: str, **kwargs: Any) -> Any:
    """The phone's compile of Continue clip for ``job_id``'s published video."""

    path = env.clip if job_id == env.job_id else unsmoothed_mp4(env.repository, job_id)
    kwargs.setdefault("video", lambda *_a, **_k: pytest.fail("a take does not use Make Video"))
    return compile_continuation(env.service, env.tmp, path, sha256_of(path), words, 7, **kwargs)


def _phone(env: Any, job_id: str, words: str, **kwargs: Any) -> Any:
    compiled = _compile(env, job_id, words, **kwargs)
    assert compiled.build is not None
    compiled.build(env.admit)
    return env.queued[-1]


def _desktop(env: Any, job_id: str, words: str, **kwargs: Any) -> Any:
    """The shared facade with the clip's scene kept and ``words`` as its motion words."""

    clip = inspect_continuation(env.service, job_id)
    continue_clip(
        env.service, clip, prompt=clip.prompt, motion_phrase=words or clip.motion_phrase, **kwargs
    )
    return env.queued[-1]


SURFACES = {"phone": _phone, "desktop": _desktop}


# ----------------------------------------------------------------------------- the scene prompt


def test_typed_words_replace_only_the_clips_motion(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    njr = _phone(env, env.job_id, "sits down on a bench")

    assert _stage(njr)["prompt"] == f"{SCENE}, sits down on a bench"
    assert _segment(njr)["prompt"] == f"{SCENE}, sits down on a bench"


def test_typed_words_are_added_to_a_clip_with_no_recorded_motion(tmp_path: Path) -> None:
    env = _setup(tmp_path, a14b_settings(prompt=SCENE, frame_count=17), count=17)

    njr = _phone(env, env.job_id, "sits down on a bench")

    assert _stage(njr)["prompt"] == f"{SCENE}, sits down on a bench"


def test_without_words_the_clips_own_prompt_is_used(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    njr = _phone(env, env.job_id, "")

    assert _stage(njr)["prompt"] == compose_prompt(SCENE, MOTION)


@pytest.mark.parametrize("surface", sorted(SURFACES))
def test_a_continuation_of_a_continuation_keeps_the_scene_and_what_it_carried(
    tmp_path: Path, surface: str
) -> None:
    env = _setup(tmp_path)
    queue = SURFACES[surface]
    first = queue(env, env.job_id, "sits down on a bench")
    finish_take(env.repository, tmp_path, first.job_id)

    read = inspect_continuation(env.service, first.job_id)
    assert (read.prompt, read.motion_phrase) == (SCENE, "sits down on a bench")

    second = queue(env, first.job_id, "looks up at the sky")

    stage = _stage(second)
    assert stage["prompt"] == f"{SCENE}, looks up at the sky"
    assert _segment(second)["negative_prompt"] == NEGATIVE
    assert _segment(second)["frame_count"] == 121
    assert [slot["helper"] for slot in stage[HELPER_LORAS_KEY]] == ["dr34ml4y-i2v-v2"]


FACE = "beautiful symmetrical face, detailed eyes"


def _face_fixed_source(tmp_path: Path) -> None:
    """The clip's source picture as ADetailer leaves it: its last stage's prompt is the face's, not the scene's."""

    picture = tmp_path / "sources" / "source.png"
    payload = {
        "stage": "adetailer",
        "stage_history": [{"stage": "txt2img", "prompt": SCENE}],
        "stage_manifest": {"stage": "adetailer", "original_prompt": FACE, "prompt": f"{FACE}, hd"},
    }
    record = build_contract_kv(payload, job_id="picture", run_id="r", stage="adetailer")
    assert write_png_metadata(picture, record)


@pytest.mark.parametrize("surface", sorted(SURFACES))
def test_a_clip_made_with_the_face_prompt_continues_with_the_pictures_scene(
    tmp_path: Path, surface: str
) -> None:
    """Owner, 2026-12-11: the scene carried is the original picture's, whether or not ADetailer was run."""

    env = _setup(tmp_path, _source_form(prompt=compose_prompt(FACE, MOTION)))
    assert inspect_continuation(env.service, env.job_id).prompt == FACE  # the picture says nothing
    _face_fixed_source(tmp_path)

    njr = SURFACES[surface](env, env.job_id, "sits down on a bench")

    assert _stage(njr)["prompt"] == f"{SCENE}, sits down on a bench"


def test_a_take_that_already_carries_the_face_prompt_continues_with_the_scene(
    tmp_path: Path,
) -> None:
    env = _setup(tmp_path, _source_form(prompt=compose_prompt(FACE, MOTION)))
    first = _phone(env, env.job_id, "sits down on a bench")  # queued before the fix
    finish_take(env.repository, tmp_path, first.job_id)
    _face_fixed_source(tmp_path)

    read = inspect_continuation(env.service, first.job_id)

    assert (read.prompt, read.motion_phrase) == (SCENE, "sits down on a bench")


def test_a_scene_typed_for_the_clip_is_kept(tmp_path: Path) -> None:
    env = _setup(tmp_path, _source_form(prompt=compose_prompt("my own scene", MOTION)))
    _face_fixed_source(tmp_path)

    assert inspect_continuation(env.service, env.job_id).prompt == "my own scene"


# ----------------------------------------------------------------------------- helpers, negative, length


@pytest.mark.parametrize("surface", sorted(SURFACES))
def test_the_clips_helper_loras_are_carried(tmp_path: Path, surface: str) -> None:
    env = _setup(tmp_path)
    source = _stage(env.repository.jobs[env.job_id]._normalized_record)

    njr = SURFACES[surface](env, env.job_id, "sits down on a bench")

    assert _stage(njr)[HELPER_LORAS_KEY] == source[HELPER_LORAS_KEY]


def test_an_explicitly_empty_helper_choice_is_honoured(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    njr = _desktop(env, env.job_id, "sits down", helper_loras=[])

    assert HELPER_LORAS_KEY not in _stage(njr)


def test_helpers_are_dropped_with_a_reason_where_the_engine_takes_none() -> None:
    from src.video.wan_helper_loras import carry_helper_loras

    spec = REG.get(TI2V_ID, TI2V_ENCODED_VERSION)

    slots, reason = carry_helper_loras(spec, HELPERS)

    assert slots == [] and "does not take helper LoRAs" in reason
    assert carry_helper_loras(spec, None) == ([], "")


@pytest.mark.parametrize("surface", sorted(SURFACES))
def test_the_takes_own_negative_wins_over_the_storyboards(tmp_path: Path, surface: str) -> None:
    env = _setup(tmp_path)
    own = _desktop(env, env.job_id, "sits down", negative_prompt="text, logo")
    finish_take(env.repository, tmp_path, own.job_id)

    njr = SURFACES[surface](env, own.job_id, "looks up")

    assert _segment(njr)["negative_prompt"] == "text, logo"


@pytest.mark.parametrize("surface", sorted(SURFACES))
def test_the_default_length_is_the_clips_own_not_the_storyboards(
    tmp_path: Path, surface: str
) -> None:
    env = _setup(tmp_path)  # the Storyboard's root is 121 frames
    short = _desktop(env, env.job_id, "sits down", frame_count=49)
    finish_take(env.repository, tmp_path, short.job_id)

    njr = SURFACES[surface](env, short.job_id, "looks up")

    assert _segment(njr)["frame_count"] == 49


def test_a_length_asked_from_the_phone_still_wins(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    njr = _phone(env, env.job_id, "", seconds=3.0)

    assert _segment(njr)["frame_count"] == 49


# ----------------------------------------------------------------------------- what the phone is told


def test_the_summary_shows_the_composed_prompt_and_what_is_carried(tmp_path: Path) -> None:
    env = _setup(tmp_path)

    compiled = _compile(env, env.job_id, "sits down on a bench")

    text = "\n".join(compiled.lines)
    assert "Prompt: a person in a blue coat" in text and "sits down on a bench" in text
    (carried,) = [line for line in compiled.lines if line.startswith("Carried from this clip")]
    assert "negative prompt" in carried and "7.6 s" in carried and "0.6/0.4" in carried
    assert env.service.store.list_trees() == []  # preparing writes nothing


def test_a_long_prompt_is_shortened_but_the_typed_motion_still_shows(tmp_path: Path) -> None:
    scene = ("a person in a blue coat stands in a park " * 12).strip()
    env = _setup(tmp_path, a14b_settings(prompt=scene, frame_count=17), count=17)

    compiled = _compile(env, env.job_id, "sits down on a bench")

    (shown,) = [line for line in compiled.lines if line.startswith("Prompt: ")]
    assert len(shown) <= len("Prompt: ") + 120
    assert "…" in shown and shown.endswith("sits down on a bench")


def test_the_identity_covers_what_is_carried(tmp_path: Path) -> None:
    with_helpers = _setup(tmp_path / "a")
    form = _source_form()
    del form[HELPER_LORAS_KEY]
    without = _setup(tmp_path / "b", form)

    identity = _compile(with_helpers, with_helpers.job_id, "").identity
    plain = _compile(without, without.job_id, "").identity

    assert any("0.6/0.4" in part for part in identity)
    assert NEGATIVE in identity and NEGATIVE in plain
    assert not any("0.6/0.4" in part for part in plain)


# ----------------------------------------------------------------------------- the Make Video fallback


def test_the_last_frame_fallback_gets_the_clips_prompt_negative_and_length(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    driven, driven_id = refused_job(tmp_path, "driving_video")
    env.repository.jobs.update(driven.jobs)
    driven_clip = env.clip.with_name(f"{WAN_A14B_ID}_{driven_id}.mp4")
    env.clip.rename(driven_clip)
    result = env.repository.jobs.pop(env.job_id).result
    env.repository.jobs[driven_id].result = _swap(result, str(env.clip), str(driven_clip))
    env.repository.jobs[driven_id].status = JobStatus.COMPLETED
    seen: dict[str, Any] = {}
    spec = REG.get(TI2V_ID, TI2V_ENCODED_VERSION)

    def video(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs, prompt=args[3])
        return spec, "preview"

    compiled = compile_continuation(
        env.service, tmp_path, driven_clip, sha256_of(driven_clip), "waves goodbye", 7, video=video
    )

    assert seen["prompt"] == "the person dances, waves goodbye"
    # 17 frames at the clip's own rate: its own length, not the fallback engine's default.
    assert seen["seconds"] and seen["seconds"] < 2
    assert "negative_prompt" in seen
    assert any(line.startswith("Carried from this clip") for line in compiled.lines)


def test_the_phones_make_video_takes_what_the_fallback_carries(tmp_path: Path) -> None:
    root = (tmp_path / "output").resolve()
    image = png(root / "frame.png", (832, 480), (40, 90, 160)).resolve()

    spec, draft = gateway_make_video(
        root,
        image,
        sha256_of(image),
        compose_prompt(SCENE, "waves goodbye"),
        5,
        seconds=121 / 16,
        negative_prompt=NEGATIVE,
        motion_phrase="waves goodbye",
        helper_loras=HELPERS,
    )

    [job] = draft.records
    stage = _stage(job)
    assert (stage["negative_prompt"], stage["frame_count"]) == (NEGATIVE, 121)
    assert stage[HELPER_LORAS_KEY] == resolve_helper_loras(spec, HELPERS)
    recorded = thaw_json(job.extra_metadata)["video_workflow"][MOTION_INTENT_FIELD]
    assert recorded["motion_phrase"] == "waves goodbye"
