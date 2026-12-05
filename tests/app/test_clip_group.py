"""CLIP-REVIEW CR-3: which clips are variants (``src/review/clip_group.py``).

Two real paths (the phone's variants and a re-run family, through the composed phone-action rig), and crafted jobs in a
repository that can be read only by id for the cases the phone cannot make (a continuation, another source image, a
family longer than six, and a job older than any recent window).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.phone_control import clips
from src.app.phone_control.clip_assembly import GROUP_NAME
from src.controller.app_controller_services.pack_model_batch_service import batch_identity
from src.queue.job_model import JobStatus
from src.review.clip_group import MAX_GROUP, VARIANTS_NAME, ClipGroupReader, source_digest
from tests.app.test_phone_control_clip_batch import BatchEnv
from tests.app.test_phone_control_clips import Env, _finished_clip, stage
from tests.helpers.review_gateway_fakes import validate_def


@pytest.fixture(autouse=True)
def _no_rife(monkeypatch):
    monkeypatch.setattr(clips, "find_rife_executable", lambda *_args: None)


@pytest.fixture
def env(tmp_path):
    environment = BatchEnv(tmp_path)
    yield environment
    environment.close()


def reader(env: Env) -> ClipGroupReader:
    return ClipGroupReader(env.repository, batch_identity)


def test_the_phone_names_its_variants_batch_as_this_module_does() -> None:
    assert GROUP_NAME == VARIANTS_NAME


# -- the real paths ------------------------------------------------------------------------------------------------


def test_a_p4_batch_is_one_group_each_clip_says_what_differs(env) -> None:
    env.queue("make_video", variants={"key": "duration_seconds", "values": [2, 3, 5]})
    (jobs,) = env.submitted

    groups = [reader(env).group_of(job.job_id) for job in jobs]

    assert all(group is not None for group in groups)
    assert len({group.group for group in groups}) == 1
    group = groups[0]
    assert [member.order for member in group.members] == [1, 2, 3]
    assert {member.job_id for member in group.members} == {job.job_id for job in jobs}
    assert [stage(job)["frame_count"] for job in jobs] == [33, 49, 81]
    by_job = {member.job_id: member for member in group.members}
    assert [by_job[job.job_id].varies for job in jobs] == ["2.1 s", "3.1 s", "5.1 s"]
    for job in jobs:
        manifest = group.manifest(job.job_id)
        assert manifest["of"] == 3
        validate_def(manifest, "clip_group")


def test_a_clip_made_alone_is_in_no_group(env) -> None:
    env.queue("make_video", settings={"duration_seconds": 3})
    ((job,),) = env.submitted

    assert reader(env).group_of(job.job_id) is None


def test_a_make_clips_batch_over_several_pictures_is_not_a_group(env) -> None:
    items = env.pictures(3)
    _summary, answer = env.make(items, settings={"duration_seconds": 3})
    assert answer.outcome == "applied", answer.receipt

    assert [reader(env).group_of(job.job_id) for job in env.queued()] == [None, None, None]


def test_a_re_run_joins_its_original_from_either_end(env) -> None:
    parent, clip = _finished_clip(env)
    env.queue("rerun_clip", path=clip, settings={"duration_seconds": 3.0, "seed": "keep"})
    ((child,),) = env.submitted
    env.submitted.clear()
    env.queue("rerun_clip", path=clip, settings={"duration_seconds": 2.0, "seed": "keep"})
    ((second,),) = env.submitted

    # A single re-run records no source digest of its own; the content-addressed name of its prepared image says it.
    assert (
        source_digest(_njr(env, child.job_id))
        == hashlib.sha256(env.image.read_bytes()).hexdigest()[:20]
    )
    seen = [reader(env).group_of(job.job_id) for job in (parent, child, second)]

    assert all(group is not None for group in seen)
    assert len({group.group for group in seen}) == 1
    assert [member.job_id for member in seen[0].members] == sorted(
        (parent.job_id, child.job_id, second.job_id), key=lambda job: _order(env, job)
    )


def _njr(env: Env, job_id: str) -> Any:
    return env.repository.get_job(job_id).snapshot["normalized_job"]


def _order(env: Env, job_id: str) -> tuple[str, str]:
    entry = env.repository.get_job(job_id)
    return (entry.created_at.isoformat(), job_id)


# -- crafted jobs, readable only by id ------------------------------------------------------------------------------

START = datetime(2026, 12, 1, tzinfo=UTC)


def _job(
    name: str,
    age: int,
    *,
    digest: str | None = "a" * 64,
    batch: tuple[str, str] | None = None,
    parent: str | None = None,
    rerun: bool = True,
    seed: int = 1,
    status: JobStatus = JobStatus.COMPLETED,
) -> SimpleNamespace:
    source: dict[str, Any] = {"kind": "video_workflow", "parent_job_id": None, "metadata": {}}
    if parent:
        marker = {"kind": "video_rerun_with_tweaks"} if rerun else {}
        source = {
            "kind": "history_replay",
            "parent_job_id": parent,
            "metadata": {
                "history_variation": {"schema": "stablenew.history-variation.v1", **marker}
            },
        }
    metadata: dict[str, Any] = {}
    if batch:
        metadata["batch"] = {
            "schema": "stablenew.batch.v1",
            "batch_id": batch[0],
            "name": batch[1],
        }
    if digest:
        metadata["video_workflow"] = {"source_identity": {"original_sha256": digest}}
    njr = {
        "job_id": name,
        "workload_kind": "video",
        "source": source,
        "provenance": {"metadata": metadata},
        "workload": {
            "config": {
                "video_workflow": {"seed": seed, "workflow_id": "w", "frame_count": 81, "fps": 16}
            }
        },
    }
    return SimpleNamespace(
        job_id=name,
        created_at=START + timedelta(minutes=age),
        status=status,
        snapshot={"normalized_job": njr},
        result={"metadata": {"video_workflow_artifact": {"output_paths": [f"C:/out/{name}.mp4"]}}},
    )


class ByIdOnly:
    """A repository that answers exact lookups only: a scan of recent jobs is an error, and the table is large."""

    def __init__(self, jobs: list[SimpleNamespace], *, filler: int = 5000) -> None:
        self.jobs = {job.job_id: job for job in jobs}
        self.filler = (
            filler  # jobs newer than any of these, which a newest-N window would hold instead
        )
        self.calls: list[str] = []

    def get_job(self, job_id: str) -> Any:
        self.calls.append("get_job")
        return self.jobs.get(job_id)

    def list_experiment_sibling_entries(
        self, job_id: str, marker: str, *, window: int = 64
    ) -> list[Any]:
        self.calls.append("siblings")
        assert window <= 64
        return [
            job
            for job in self.jobs.values()
            if marker
            in str(job.snapshot["normalized_job"]["provenance"]["metadata"].get("batch", ""))
        ]

    def read_review_child_rows(
        self, *, parent_job_ids=(), parent_artifact_ids=(), limit: int = 2000
    ) -> list[Any]:
        self.calls.append("children")
        return [
            job
            for job in self.jobs.values()
            if job.snapshot["normalized_job"]["source"].get("parent_job_id") in set(parent_job_ids)
        ]


def crafted(*jobs: SimpleNamespace, filler: int = 5000) -> ClipGroupReader:
    return ClipGroupReader(ByIdOnly(list(jobs), filler=filler), batch_identity)


def test_a_group_older_than_any_recent_window_is_found_by_id() -> None:
    repository = ByIdOnly(
        [_job(f"v{n}", n, batch=("b1", "Clip variants: Seed"), seed=n) for n in range(1, 5)],
        filler=100_000,
    )

    group = ClipGroupReader(repository, batch_identity).group_of("v3")

    assert group is not None and group.of == 4
    assert [member.varies for member in group.members] == ["Seed 1", "Seed 2", "Seed 3", "Seed 4"]
    assert set(repository.calls) <= {"get_job", "siblings", "children"}


def test_a_continuation_is_not_a_variant() -> None:
    parent = _job("p", 0)
    continuation = _job("c", 1, parent="p", rerun=False)

    assert crafted(parent, continuation).group_of("c") is None
    assert crafted(parent, continuation).group_of("p") is None


def test_a_re_run_of_another_picture_is_not_in_the_family() -> None:
    parent = _job("p", 0)
    other = _job("r", 1, parent="p", digest="b" * 64)

    assert crafted(parent, other).group_of("r") is None


def test_a_re_run_that_froze_no_source_is_not_assumed_to_share_it() -> None:
    parent = _job("p", 0)
    unknown = _job("r", 1, parent="p", digest=None)

    assert crafted(parent, unknown).group_of("p") is None


def test_a_batch_over_two_pictures_is_not_variants_even_when_it_has_the_name() -> None:
    first = _job("a", 0, batch=("b1", "Clip variants: Seed"), digest="a" * 64)
    second = _job("b", 1, batch=("b1", "Clip variants: Seed"), digest="c" * 64)

    assert crafted(first, second).group_of("a") is None


@pytest.mark.parametrize(
    "name", ["Clips: portrait · 3 pictures", "Packs x models: 4", "Video Workflow batch"]
)
def test_other_batches_are_not_groups(name) -> None:
    jobs = [_job(f"j{n}", n, batch=("b1", name)) for n in range(3)]

    assert crafted(*jobs).group_of("j1") is None


def test_a_long_family_splits_by_age_and_an_earlier_group_never_moves() -> None:
    chain = [_job("r0", 0)] + [_job(f"r{n}", n, parent=f"r{n - 1}") for n in range(1, 9)]

    first = crafted(*chain).group_of("r2")
    second = crafted(*chain).group_of("r7")
    with_more = crafted(*chain, _job("r9", 9, parent="r8")).group_of("r2")

    assert [member.job_id for member in first.members] == [f"r{n}" for n in range(MAX_GROUP)]
    assert [member.job_id for member in second.members] == ["r6", "r7", "r8"]
    assert first.group != second.group
    assert with_more.group == first.group, "a later member does not change an earlier group"


def test_a_failed_member_still_holds_its_place() -> None:
    jobs = [
        _job("a", 0, batch=("b1", "Clip variants: Seed")),
        _job("b", 1, batch=("b1", "Clip variants: Seed"), status=JobStatus.FAILED),
    ]

    group = crafted(*jobs).group_of("a")

    assert group is not None and [member.order for member in group.members] == [1, 2]
    assert group.member("b").outputs == ("C:/out/b.mp4",)


def test_an_unknown_or_unreadable_job_is_no_group() -> None:
    assert crafted().group_of("nothing") is None
    broken = SimpleNamespace(get_job=lambda _id: (_ for _ in ()).throw(OSError("locked")))
    assert ClipGroupReader(broken, batch_identity).group_of("x") is None
