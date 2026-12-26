"""PHONE-ENGINE on the PC: the ``engine_info`` section, what the phone's engine sheet says about each engine.

Real engine catalog, the real Follow engine (Animate 2) and the desktop's own tally; History entries are stand-ins with
the shape of the job repository's, because no job is run. Nothing here contacts a backend.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import src.controller.video_workflow_controller as workflow_controller
from src.app.phone_control import engine_info
from src.app.phone_control.engine_info import (
    RECENT,
    engine_info_body,
    engine_info_section,
    recent_results,
)
from src.app.phone_control.follow import FollowHandler
from src.app.phone_control.plan import ControlContext
from src.app.phone_control.prep_worker import PrepWorker
from src.app.phone_control.sections_engines import engine_catalog
from src.learning.clip_review_tallies import MIN_RATED
from src.queue.job_model import JobStatus
from src.review.clip_review import SavedClipRating
from src.video.follow_clip import follow_engine
from src.video.make_modes import mode_engine
from tests.helpers.experimental_drive import offer_experimental_drive
from tests.helpers.review_gateway_fakes import validate_def

NOON = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def follow(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "appdata"))
    monkeypatch.delenv("STABLENEW_MOTION_LIBRARY_DIR", raising=False)
    engine = follow_engine(workflow_controller.VideoWorkflowController(app_controller=None))
    assert engine is not None
    return engine


def _job(workflow: str, n: int, status: JobStatus = JobStatus.COMPLETED) -> Any:
    """A history entry for a clip made on ``workflow``; larger ``n`` is newer."""

    at = NOON + timedelta(minutes=n)
    return SimpleNamespace(
        job_id=f"job-{workflow}-{n}",
        status=status,
        created_at=at - timedelta(minutes=1),
        completed_at=at,
        snapshot={
            "normalized_job": {
                "stages": [{"stage_type": "video_workflow"}],
                "config": {"video_workflow": {"workflow_id": workflow, "backend_id": "comfy"}},
            }
        },
    )


def _history(workflow: str, count: int, **kwargs: Any) -> list[Any]:
    """Newest first, as the repository lists them."""

    return [_job(workflow, n, **kwargs) for n in range(count, 0, -1)]


def _rating(job_id: str, motion: str = "good", *, revision: int = 1) -> SavedClipRating:
    return SavedClipRating(
        job_id=job_id,
        artifact_sha256="a" * 64,
        revision=revision,
        decision_record_id=f"rec-{job_id}-{revision}",
        categories={"motion": motion, "identity": "good"},
    )


def _entry(body: dict[str, Any], engine_id: str) -> dict[str, Any]:
    [found] = [item for item in body["engines"] if item["id"] == engine_id]
    return found


# -- what is said about each engine -------------------------------------------------------------------------------------


def test_every_engine_is_said_once_and_the_section_fits_the_schema(follow) -> None:
    catalog = engine_catalog()

    body = engine_info_body(catalog, follow, [], {})

    validate_def(body, "section_body_engine_info")
    ids = [item["id"] for item in body["engines"]]
    assert len(ids) == len(set(ids))
    assert {engine.workflow_id for engine in catalog.engines} <= set(ids)
    assert follow.workflow_id in ids
    assert "\\" not in json.dumps(body) and "/" not in json.dumps(
        [e["label"] for e in body["engines"]]
    )


def test_approved_experimental_and_warnings_are_the_pickers_own_reading(
    follow, monkeypatch
) -> None:
    # The picker's own drive is approved; its rollback version is the experimental reading.
    offer_experimental_drive(monkeypatch)
    follow = follow_engine(workflow_controller.VideoWorkflowController(app_controller=None))
    catalog = engine_catalog()

    body = engine_info_body(catalog, follow, [], {})

    for engine in catalog.engines:
        said = _entry(body, engine.key)
        assert said["approved"] is engine.entry["approved"]
        assert said["experimental"] is engine.entry["experimental"]
        assert said["warnings"] == engine.entry["warnings"][:6]
    shown = mode_engine(follow.record)
    said = _entry(body, follow.workflow_id)
    assert (said["approved"], said["experimental"]) == (shown.approved, shown.experimental)
    assert said["warnings"], "the experimental warning is shown, never blocking"
    assert said["length"]["fps"] == 24 and said["length"]["max_s"] == 5.0


def test_align_is_offered_on_the_follow_engine_alone(follow) -> None:
    body = engine_info_body(engine_catalog(), follow, [], {})

    offers = [item["id"] for item in body["engines"] if item["align"]["offer"]]
    assert follow.aligns is True
    assert offers == [follow.workflow_id]
    assert _entry(body, follow.workflow_id)["follow"] is True
    assert all(
        item["follow"] is False for item in body["engines"] if item["id"] != follow.workflow_id
    )
    # An engine that cannot take Align Motion is never offered it, whatever the picker says.
    assert all(not item["align"]["offer"] or item["align"]["supported"] for item in body["engines"])


def test_a_pc_without_a_follow_engine_offers_no_align(follow) -> None:
    body = engine_info_body(engine_catalog(), None, [], {})

    validate_def(body, "section_body_engine_info")
    assert not any(item["align"]["offer"] or item["follow"] for item in body["engines"])


def test_an_engine_the_catalog_and_follow_share_is_said_once_with_the_follow_offer(follow) -> None:
    catalog = engine_catalog()
    shared = catalog.engines[0]
    twin = SimpleNamespace(
        workflow_id=shared.workflow_id,
        label="Shared",
        aligns=True,
        record=follow.record,
        policy=follow.policy,
    )

    body = engine_info_body(catalog, twin, [], {})  # type: ignore[arg-type]

    [said] = [item for item in body["engines"] if item["id"] == shared.workflow_id]
    assert said["follow"] is True and said["align"]["offer"] is True


# -- the last ten results ------------------------------------------------------------------------------------------------


def test_only_the_last_ten_finished_clips_of_an_engine_are_counted(follow) -> None:
    catalog = engine_catalog()
    other = catalog.engines[0].workflow_id
    entries = _history(other, 14)

    body = engine_info_body(catalog, follow, entries, {})

    results = _entry(body, other)["results"]
    assert results["count"] == RECENT == len(results["recent"])
    assert results["recent"][0]["at"] > results["recent"][-1]["at"], "newest first"
    assert results["recent"][0]["at"] == "2026-12-10T12:14:00Z"
    assert _entry(body, follow.workflow_id)["results"]["count"] == 0


def test_finished_and_failed_clips_count_and_nothing_else_does(follow) -> None:
    flow = follow.workflow_id
    entries = [
        _job(flow, 6, JobStatus.FAILED),
        _job(flow, 5, JobStatus.RUNNING),
        _job(flow, 4, JobStatus.CANCELLED),
        _job(flow, 3, JobStatus.COMPLETED),
        _job("some_picture_pipeline", 2),
    ]
    entries.append(SimpleNamespace(**{**vars(_job(flow, 1)), "snapshot": None}))

    found = recent_results(entries, [flow])[flow]

    assert [(r.job_id, r.ok) for r in found] == [(f"job-{flow}-6", False), (f"job-{flow}-3", True)]
    body = engine_info_body(engine_catalog(), follow, entries, {})
    results = _entry(body, flow)["results"]
    assert (results["count"], results["ok"], results["failed"]) == (2, 1, 1)


def test_an_engine_with_no_rated_clip_says_so_with_an_empty_ratings_list(follow) -> None:
    entries = _history(follow.workflow_id, 3)

    body = engine_info_body(engine_catalog(), follow, entries, {})

    results = _entry(body, follow.workflow_id)["results"]
    assert results["count"] == 3 and results["rated"] == 0
    assert results["ratings"] == [] and not any(item["rated"] for item in results["recent"])


def test_ratings_are_the_desktops_tally_of_the_clips_that_were_rated(follow) -> None:
    flow = follow.workflow_id
    entries = _history(flow, 12)
    rated = {
        f"job-{flow}-12": _rating(f"job-{flow}-12", "good"),
        f"job-{flow}-11": _rating(f"job-{flow}-11", "bad"),
        f"job-{flow}-10": _rating(f"job-{flow}-10", "good"),
        # Older than the last ten: rated, but not one of this engine's last ten results.
        f"job-{flow}-1": _rating(f"job-{flow}-1", "good"),
    }

    body = engine_info_body(engine_catalog(), follow, entries, rated)

    validate_def(body, "section_body_engine_info")
    results = _entry(body, flow)["results"]
    assert results["count"] == 10 and results["rated"] == 3
    assert [item["rated"] for item in results["recent"]] == [True, True, True] + [False] * 7
    by_id = {item["id"]: item for item in results["ratings"]}
    assert (by_id["motion"]["rated"], by_id["motion"]["good"]) == (3, 2)
    assert (by_id["identity"]["rated"], by_id["identity"]["good"]) == (3, 3)
    assert "action" not in by_id, "a category nothing was rated on is left out"
    # The desktop never averages categories into one score, and neither does the phone's section.
    assert not any("average" in key or "score" in key for key in results)
    assert MIN_RATED > RECENT, "the desktop's 'not enough' bar is not applied to ten clips"


def test_a_clip_rated_for_another_engine_is_not_counted(follow) -> None:
    other = engine_catalog().engines[0].workflow_id
    entries = _history(other, 2) + _history(follow.workflow_id, 2)
    rated = {f"job-{other}-2": _rating(f"job-{other}-2")}

    body = engine_info_body(engine_catalog(), follow, entries, rated)

    assert _entry(body, other)["results"]["rated"] == 1
    assert _entry(body, follow.workflow_id)["results"]["rated"] == 0


# -- reading History and the ratings -----------------------------------------------------------------------------------


class Repository:
    def __init__(self, entries: list[Any]) -> None:
        self.entries, self.asked = entries, []

    def list_recent_jobs(self, statuses: Any = None, limit: int = 0, stop: Any = None) -> list[Any]:
        self.asked.append((set(statuses or ()), limit))
        return self.entries


def test_the_section_reads_the_finished_jobs_of_history_and_the_rating_records(
    follow, tmp_path, monkeypatch
) -> None:
    flow = follow.workflow_id
    repository = Repository(_history(flow, 3))
    seen: list[Path] = []

    def read(path: Path) -> dict[tuple[str, str], SavedClipRating]:
        seen.append(Path(path))
        row = _rating(f"job-{flow}-3")
        return {(row.job_id, row.artifact_sha256): row}

    monkeypatch.setattr(engine_info, "read_clip_reviews", read)

    section = engine_info_section(
        engine_catalog(), follow, repository=repository, records_path=tmp_path / "records.jsonl"
    )

    assert section.name == "engine_info"
    assert repository.asked == [({JobStatus.COMPLETED, JobStatus.FAILED}, engine_info.SCANNED)]
    assert seen == [tmp_path / "records.jsonl"]
    assert _entry(section.body, flow)["results"]["rated"] == 1
    validate_def(dict(section.body), "section_body_engine_info")


def test_what_cannot_be_read_leaves_every_engine_with_no_results(
    follow, tmp_path, monkeypatch
) -> None:
    class Broken:
        def list_recent_jobs(self, **_kw: Any) -> list[Any]:
            raise RuntimeError("database is locked")

    def unreadable(_path: Path) -> dict[Any, Any]:
        raise OSError("records are locked")

    monkeypatch.setattr(engine_info, "read_clip_reviews", unreadable)

    section = engine_info_section(
        engine_catalog(), follow, repository=Broken(), records_path=tmp_path / "r.jsonl"
    )

    validate_def(dict(section.body), "section_body_engine_info")
    assert all(item["results"]["count"] == 0 for item in section.body["engines"])
    bare = engine_info_section(engine_catalog(), follow)
    assert all(item["results"]["count"] == 0 for item in bare.body["engines"])


# -- publishing -------------------------------------------------------------------------------------------------------


def test_the_section_is_published_only_to_a_gateway_that_lists_the_feature(
    follow, monkeypatch
) -> None:
    handler = FollowHandler(PrepWorker())
    monkeypatch.setattr(FollowHandler, "_engine", lambda self, context: follow)
    context = ControlContext(repository=Repository(_history(follow.workflow_id, 1)))

    sources = handler.section_sources(context)

    [mine] = [source for source in sources if source.feature == "engine_info"]
    assert {source.feature for source in sources} == {
        "follow_motion",
        "follow_setting",
        "engine_info",
    }
    assert engine_info.FEATURE == "engine_info"
    [section] = list(mine.build())
    assert section.name == "engine_info"
    assert _entry(section.body, follow.workflow_id)["results"]["count"] == 1
    assert mine.build_every >= 60.0, "it reads History: not every few seconds"
