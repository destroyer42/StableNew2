"""MATRIX-CONTINUE-CLIP: a ``video_workflow`` entry that continues a finished clip builds what Continue builds.

The real validator, planner, service, Storyboard service and builder over the Storyboard fakes; no ComfyUI and no GPU.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.batch_inbox import BatchRejected
from src.app.batch_inbox.continuation import ClipContinuer
from src.app.batch_inbox.planning import VideoWorkflowPlanner, plan_batch
from src.app.batch_inbox.schema import INTENT_VIDEO_WORKFLOW
from src.app.batch_inbox.service import BatchInboxService
from src.app.batch_inbox.store import InboxStore
from src.controller.continue_clip import (
    choose_handoff,
    continuation_frames,
    continue_clip,
    inspect_continuation,
)
from src.controller.storyboard_submission_service import StoryboardSubmissionService
from src.queue.job_model import JobStatus
from src.video.handoff_frame import DEFAULT_PICK
from src.video.storyboard_tree_store import StoryboardTreeStore
from tests.app.batch_inbox.test_validator import parse
from tests.helpers.storyboard_380 import REG, FakeRepository, builder, frames_out_job


class _Repository(FakeRepository):
    def get_job_entries(self, job_ids: list[str]) -> dict[str, Any]:
        return {i: self.jobs[i] for i in job_ids if i in self.jobs}


class _Jobs:
    def __init__(self, repository: _Repository) -> None:
        self.history_store = repository
        self.queue = SimpleNamespace(held_batches=lambda: (), is_dispatch_fenced=lambda: False)
        self.njrs: list[Any] = []

    def submit_njrs(self, njrs: list[Any], policy: Any) -> list[str]:
        self.njrs.extend(njrs)
        return [self.history_store.add(njr, status=JobStatus.QUEUED) for njr in njrs]


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.delenv("STABLENEW_RIFE_EXE", raising=False)
    monkeypatch.setenv("PATH", "")


class Scene:
    """A finished clip in the output folder, and the inbox's planner over it."""

    def __init__(self, inbox: Any, tmp_path: Path) -> None:
        source, self.job_id, self.frames = frames_out_job(inbox.root, count=81)
        self.repository = _Repository(jobs=dict(source.jobs), files=dict(source.files))
        self.jobs = _Jobs(self.repository)
        self.inbox = inbox
        self.trees = tmp_path / "trees"
        self.clip = source.files[self.job_id]["comfy_original"]
        self.builder = builder(inbox.root)
        self.continuer = ClipContinuer(self.service, output_root=inbox.root)
        self.planner = VideoWorkflowPlanner(self.builder, continuer=self.continuer)
        opened = inspect_continuation(self.service(), self.job_id)
        self.engine = (opened.workflow_id, opened.workflow_version)

    def service(self) -> StoryboardSubmissionService:
        return StoryboardSubmissionService(
            njr_builder=self.builder,
            workflow_registry=REG,
            job_service=lambda: self.jobs,
            repository=lambda: self.repository,
            store=StoryboardTreeStore(self.trees),
            output_root=lambda: str(self.inbox.root),
            draw_seed=lambda: 4242,
        )

    def batch(self, fields: dict[str, Any] | None = None, **changes: Any) -> dict[str, Any]:
        video = self.inbox.video(
            workflow=self.engine[0],
            version=self.engine[1],
            fields={"continue_from": str(self.clip), "smooth": False, **(fields or {})},
            **changes,
        )
        if "sources" not in changes:
            del video["sources"]
        return self.inbox.batch(intents=[video], accepted_warnings=["experimental_workflow"])

    def plan(self, raw: dict[str, Any]) -> Any:
        return plan_batch(parse(self.inbox, raw), {INTENT_VIDEO_WORKFLOW: self.planner})

    def storyboards(self) -> list[Any]:
        return self.service().store.trees()


@pytest.fixture
def scene(inbox, tmp_path: Path) -> Scene:
    return Scene(inbox, tmp_path)


def _extra(njr: Any) -> dict[str, Any]:
    return dict(njr.stage_chain[0].extra)


def _admit(scene: Scene, tmp_path: Path, raw: dict[str, Any]) -> tuple[Any, BatchInboxService]:
    store = InboxStore(tmp_path / "batch-inbox")
    store.ensure()
    temp = store.incoming / "b.tmp"
    temp.write_bytes(scene.inbox.encode(raw))
    os.replace(temp, store.incoming / f"{raw['batch_id']}.batch.json")
    service = BatchInboxService(
        store,
        scene.jobs,
        {INTENT_VIDEO_WORKFLOW: scene.planner},
        source_roots=[scene.inbox.root],
    )
    return service.tick(), service


def test_planning_writes_no_storyboard_and_queues_nothing(scene) -> None:
    plan = scene.plan(scene.batch({"seed": 7}))

    (job,) = plan.jobs
    assert job.commit is not None and plan.needs_ok == ()
    assert scene.storyboards() == [] and scene.jobs.njrs == []
    assert not (scene.inbox.root / "storyboards").exists()


def test_the_queued_job_is_the_one_continue_builds(scene, tmp_path: Path) -> None:
    other = Scene(scene.inbox, tmp_path / "pc")  # the same clip, continued on the PC
    other.repository.jobs = dict(scene.repository.jobs)
    other.clip, other.job_id = scene.clip, scene.job_id

    result, _service = _admit(scene, tmp_path, scene.batch({"seed": 7}))

    assert result.state == "admitted", result.detail
    (queued,) = scene.jobs.njrs
    assert queued.job_id == result.admitted[0]
    (tree,) = scene.storyboards()
    assert [list(take.attempts) for take in tree.takes] == [[queued.job_id]]

    pc = other.service()
    clip = inspect_continuation(pc, other.job_id)
    frames = continuation_frames(pc, clip, str(tmp_path))
    continue_clip(
        pc,
        clip,
        prompt=clip.prompt,
        motion_phrase=clip.motion_phrase,
        seed="7",
        handoff=choose_handoff(clip, frames, DEFAULT_PICK),
        experimental_opt_in=True,
        smooth=False,
    )
    (made,) = other.jobs.njrs
    ignored = {"sequence_metadata", "storyboard", "warning_surface"}
    ours, theirs = _extra(queued), _extra(made)
    for name in ("workflow_id", "workflow_version", "prompt", "negative_prompt", "frame_count"):
        assert ours.get(name) == theirs.get(name), name
    assert set(ours) - ignored == set(theirs) - ignored


def test_the_batch_fields_replace_the_clips_own(scene, tmp_path: Path) -> None:
    fields = {"prompt": "the person turns", "negative_prompt": "blur", "frames": 49, "seed": 11}
    result, _service = _admit(scene, tmp_path, scene.batch(fields))

    assert result.state == "admitted", result.detail
    plan = _extra(scene.jobs.njrs[0])
    segment = plan["sequence_metadata"]["segments"][-1]
    assert (segment["prompt"], segment["negative_prompt"]) == ("the person turns", "blur")
    assert segment["frame_count"] == 49


@pytest.mark.parametrize(
    ("fields", "words"),
    [
        ({"seedvr2": {}}, "cannot go with 'seedvr2'"),
        ({"smooth": {"factor": 4}}, "true or false only"),
    ],
)
def test_the_file_refuses_what_continue_cannot_apply(scene, fields, words) -> None:
    with pytest.raises(BatchRejected) as refused:
        parse(scene.inbox, scene.batch(fields))
    assert words in refused.value.detail


def test_a_source_picture_is_refused(scene) -> None:
    raw = scene.batch(sources=[str(scene.inbox.source)])
    with pytest.raises(BatchRejected, match="takes no sources"):
        parse(scene.inbox, raw)


def test_a_clip_outside_the_roots_is_refused(scene) -> None:
    with pytest.raises(BatchRejected) as refused:
        parse(scene.inbox, scene.batch({"continue_from": str(scene.inbox.outside)}))
    assert "allowed root" in refused.value.detail


def test_a_clip_outside_the_output_folder_is_refused(scene) -> None:
    scene.continuer._output_root = scene.inbox.root / "somewhere-else"
    with pytest.raises(BatchRejected, match="not inside the app's output folder"):
        scene.plan(scene.batch())


def test_a_file_no_job_made_is_refused(scene) -> None:
    stray = scene.inbox.root / "holiday.mp4"
    stray.write_bytes(b"not ours")
    with pytest.raises(BatchRejected, match="no StableNew job made this file"):
        scene.plan(scene.batch({"continue_from": str(stray)}))


def test_a_clip_whose_job_did_not_complete_is_refused(scene) -> None:
    scene.repository.jobs[scene.job_id].status = JobStatus.FAILED
    with pytest.raises(BatchRejected, match="has not completed"):
        scene.plan(scene.batch())


def test_another_engine_than_the_clips_is_refused(scene) -> None:
    raw = scene.batch()
    raw["intents"][0].update(workflow="wan22_ti2v_5b_i2v_v1", version="1.3.0")
    with pytest.raises(BatchRejected, match="keeps the clip's engine"):
        scene.plan(raw)


def test_a_clip_deleted_after_planning_rejects_the_batch(scene, tmp_path: Path) -> None:
    store = InboxStore(tmp_path / "batch-inbox")
    store.ensure()
    planned = scene.plan(scene.batch())
    scene.repository.jobs[scene.job_id].status = JobStatus.FAILED
    service = BatchInboxService(store, scene.jobs, {}, source_roots=[scene.inbox.root])
    with pytest.raises(BatchRejected, match="has not completed"):
        service._admit(planned.jobs)
    assert scene.jobs.njrs == [] and scene.storyboards() == []


def test_a_warning_the_file_does_not_accept_queues_nothing(scene, tmp_path: Path) -> None:
    raw = scene.batch()
    raw["intents"][0]["fields"]["smooth"] = True  # no RIFE here: the build warns
    result, _service = _admit(scene, tmp_path, raw)

    assert result.state == "needs_ok", result.detail
    assert scene.jobs.njrs == [] and scene.storyboards() == []
