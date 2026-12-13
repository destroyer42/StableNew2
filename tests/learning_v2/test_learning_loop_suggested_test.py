"""AUDIT-22E: the "Test the recipe for <model>" card carries the planner's suggested next test.

Hermetic: temp records, repository and profile store. No backend, model, GPU, network or queue.
"""

from __future__ import annotations

import copy
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore
from src.gui.controllers import learning_loop_loader as loader
from src.learning import learning_digest as ld
from src.learning.decision_rates import FACTOR_MODEL
from src.queue.job_model import Job
from src.queue.job_repository import JobRepository
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.learning_v2.intelligence_fixtures_830 import (
    BASELINE,
    MODEL,
    RESOURCES,
    SHA,
    conflicting_steps_catalog,
    resolver,
    write_log,
)
from tests.learning_v2.test_learning_loop_accept_loop2 import _decision_rows

OTHER = "other.safetensors"
#: A card names its model as the job facts do, without the extension.
MINE, THEIRS = "test", "other"
#: WebUI titles carry a hash; the planner is asked about the plain file name.
LISTED = (f"{MODEL} [0123456789]", OTHER)


def _controller(baseline: Any = None, models: tuple[str, ...] = LISTED) -> SimpleNamespace:
    """What ``capture`` reads of the Learning controller."""

    return SimpleNamespace(
        authoring_baseline=baseline or (lambda: copy.deepcopy(BASELINE)),
        app_state=SimpleNamespace(resources={**copy.deepcopy(RESOURCES), "models": list(models)}),
    )


def _loop(tmp_path: Path, learning: Any) -> loader.LearningLoop:
    """Two models whose keep rates differ, with no controlled test of either."""

    database = tmp_path / "jobs.sqlite3"
    repository = JobRepository(database)
    rows: list[dict[str, Any]] = []
    for job_id, model, kept, deleted in (("mine", MODEL, 90, 10), ("theirs", OTHER, 50, 50)):
        record = make_pipeline_njr(job_id=job_id, stage_chain=[make_stage_config(model=model)])
        job = Job(
            job_id=job_id,
            snapshot={"normalized_job": record.to_dict()},
            created_at=datetime(2026, 1, 1),
        )
        job._normalized_record = record  # type: ignore[attr-defined]
        repository.record_job_submission(job)
        rows += _decision_rows(job_id, kept, deleted)
    profiles = GenerationProfileService(
        GenerationProfileStore(tmp_path / "profiles"), resolver(), research=lambda: ()
    )
    loop = loader.LearningLoop(
        write_log(tmp_path / "learning_records.jsonl", rows),
        database,
        profiles=profiles,
        experiments_root=tmp_path / "experiments",
        learning=learning,
    )
    loop.capture()
    return loop


def _cards(loop: loader.LearningLoop) -> dict[str, ld.Proposal]:
    return {
        card.model: card
        for card in loop.load().proposals
        if card.kind == ld.KIND_TEST_THIS and card.factor == FACTOR_MODEL
    }


@pytest.fixture(autouse=True)
def _catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loader, "load_operator_catalog", conflicting_steps_catalog)


def test_a_model_card_names_the_suggested_test_and_loading_writes_nothing(tmp_path: Path) -> None:
    loop = _loop(tmp_path, _controller())
    before = sorted(path.name for path in tmp_path.iterdir())

    card = _cards(loop)[MINE]

    assert card.action_id and card.images and card.images <= ld.MAX_TEST_IMAGES
    assert len(card.reasons) == 3 and "steps" in card.reasons[-1].lower()
    assert sorted(path.name for path in tmp_path.iterdir()) == before  # no experiments folder


def test_the_shared_sources_are_read_once_for_several_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real = loader.load_sources

    def counted(context: Any, **kwargs: Any) -> Any:
        calls.append(context.target.identity.display_name)
        return real(context, **kwargs)

    monkeypatch.setattr(loader, "load_sources", counted)

    cards = _cards(_loop(tmp_path, _controller()))

    assert set(cards) == {MINE, THEIRS} and all(card.action_id for card in cards.values())
    assert len(calls) == 1


def test_a_turbo_checkpoint_gets_no_suggested_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loader, "_checkpoint_variants", lambda: {SHA: "turbo"})

    card = _cards(_loop(tmp_path, _controller()))[MINE]

    assert not card.action_id and card.images is None and len(card.reasons) == 2


def test_a_model_the_list_does_not_offer_gets_no_suggested_test(tmp_path: Path) -> None:
    cards = _cards(_loop(tmp_path, _controller(models=(MODEL,))))

    assert cards[MINE].action_id and not cards[THEIRS].action_id


def _no_baseline() -> Any:
    raise RuntimeError("no Pipeline tab")


@pytest.mark.parametrize("learning", [None, _controller(_no_baseline)])
def test_without_a_planning_baseline_the_cards_stay(tmp_path: Path, learning: Any) -> None:
    card = _cards(_loop(tmp_path, learning))[MINE]

    assert not card.action_id and card.images is None
