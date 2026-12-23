"""LEARN-LOOP LOOP-2: accept, Undo and the journal (hermetic: temp records, repository and profile store).

No backend, model, GPU, network or queue. Confirmation is passed in.
"""

from __future__ import annotations

import ast
import hashlib
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from src.controller.app_controller_services import pack_model_batch_service as batches
from src.controller.app_controller_services.pack_model_batch_recipes import ModelRecipe
from src.controller.app_controller_services.pack_model_batch_settings import (
    SOURCE_RECIPE,
    ModelSettings,
)
from src.generation_profiles.contract import KIND_LEARNING, ProfileRef
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore
from src.gui.controllers.learning_loop_loader import LearningLoop
from src.learning import learning_digest as ld
from src.learning import learning_journal as journal
from src.learning import proposal_decisions as acts
from src.learning.decision_rates import Decision
from src.learning.learning_analytics import LearningAnalytics
from src.learning.learning_record import PROPOSAL_DECISION_KIND, LearningRecordWriter
from src.learning.recommendation_engine import RecommendationEngine
from src.queue.job_model import Job
from src.queue.job_repository import JobRepository
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.learning_v2.intelligence_fixtures_830 import MODEL, rating_rows, resolver, write_log

WORKING = {"model": MODEL, "steps": 20, "cfg_scale": 7.0, "sampler_name": "Euler"}
CUSTOM = "custom-mine"


class World:
    """One temp evidence file, profile store and job repository."""

    def __init__(self, tmp_path: Path, rows: list[dict[str, Any]] | None = None) -> None:
        self.records = write_log(
            tmp_path / "learning_records.jsonl", rating_rows("exp-1") if rows is None else rows
        )
        self.store = GenerationProfileStore(tmp_path / "profiles")
        self.profiles = GenerationProfileService(self.store, resolver(), research=lambda: ())
        self.database = tmp_path / "jobs.sqlite3"
        self.loop = LearningLoop(self.records, self.database, profiles=self.profiles)
        self.writer = LearningRecordWriter(self.records)
        self.identity = self.profiles.resolve(MODEL).identity.key

    def card(self, kind: str = ld.KIND_MAKE_DEFAULT) -> ld.Proposal:
        return next(p for p in self.loop.load().proposals if p.kind == kind)

    def favorite(self) -> ProfileRef | None:
        return self.store.favorite_for(self.identity)

    def decisions(self) -> tuple[acts.ProposalDecision, ...]:
        return acts.read_decisions(self.records)

    def applied_steps(self) -> Any:
        _plan, profile = self.profiles.plan_for_model(MODEL, WORKING)
        return profile.settings.get("steps") if profile else None

    def set_custom_favorite(self) -> ProfileRef:
        saved = self.store.save_custom(
            "Mine", self.profiles.resolve(MODEL).identity, {"steps": 22}, profile_id=CUSTOM
        )
        self.profiles.set_favorite(MODEL, saved.ref)
        return ProfileRef("custom", CUSTOM, None)

    def append(self, rows: list[dict[str, Any]]) -> None:
        with self.records.open("a", encoding="utf-8") as handle:
            handle.write(write_log(self.records.with_name("more.jsonl"), rows).read_text("utf-8"))

    def revisions(self) -> list[Any]:
        return self.store.list_latest(KIND_LEARNING)


def _job(job_id: str, steps: int, created: datetime, metadata: dict[str, Any] | None = None) -> Job:
    record = make_pipeline_njr(
        job_id=job_id, stage_chain=[make_stage_config(model=MODEL, steps=steps, cfg_scale=7.0)]
    )
    if metadata:
        record = replace(record, provenance=replace(record.provenance, metadata=metadata))
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()}, created_at=created)
    job._normalized_record = record  # type: ignore[attr-defined]
    return job


def _decision_rows(job_id: str, kept: int, deleted: int) -> list[dict[str, Any]]:
    return [
        {
            "primary_model": MODEL,
            "primary_steps": 30,
            "metadata": {
                "record_kind": "review_disposition",
                "artifact_sha256": hashlib.sha256(f"{job_id}-{index}".encode()).hexdigest(),
                "review_disposition": "retain" if index < kept else "discard",
                "image_path": f"C:/out/{job_id}-{index}.png",
                "source_job_id": job_id,
            },
        }
        for index in range(kept + deleted)
    ]


# -- accept, apply, undo ------------------------------------------------------------------------------------------


def test_accept_publishes_favourites_and_the_model_picker_uses_it(tmp_path: Path) -> None:
    world = World(tmp_path)
    assert world.applied_steps() is None and world.revisions() == []

    message = world.loop.accept(world.card())

    [profile] = world.revisions()
    assert world.favorite() == ProfileRef(KIND_LEARNING, profile.profile_id, None)
    assert world.applied_steps() == 40
    plan, applied = world.profiles.plan_for_model(MODEL, WORKING)
    assert applied == profile and plan.changes["steps"] == 40
    assert "recipe" in message
    [row] = world.decisions()
    assert (row.decision, row.kind, row.channel) == (acts.ACCEPTED, ld.KIND_MAKE_DEFAULT, "desktop")
    assert row.profile == profile.ref and row.previous_favorite is None
    assert row.identity_key == world.identity and row.evidence_fingerprint
    assert not [p for p in world.loop.load().proposals if p.kind == ld.KIND_MAKE_DEFAULT]


@pytest.mark.parametrize("had_favorite", [False, True], ids=["no favourite", "a custom favourite"])
def test_undo_puts_the_previous_favourite_back_and_deletes_nothing(
    tmp_path: Path, had_favorite: bool
) -> None:
    world = World(tmp_path)
    previous = world.set_custom_favorite() if had_favorite else None
    world.loop.accept(world.card())
    [accepted] = world.decisions()
    assert accepted.previous_favorite == previous

    [entry] = world.loop.load().journal
    assert entry.undoable
    world.loop.undo(entry.decision_id)

    assert world.favorite() == previous
    assert world.applied_steps() == (22 if had_favorite else None)
    assert len(world.revisions()) == 1  # the published revision stays
    undone = world.decisions()[-1]
    assert (undone.decision, undone.undoes) == (acts.UNDONE, accepted.decision_id)
    newest, original = world.loop.load().journal
    assert "undid" in newest.headline and not newest.undoable
    assert "(undone)" in original.headline and not original.undoable
    assert world.card().previous_favorite == previous  # offered again


def test_accepting_a_published_profile_publishes_nothing_more(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.loop.accept(world.card())
    world.loop.undo(world.decisions()[0].decision_id)

    card = world.card()
    assert card.profile is not None
    world.loop.accept(card)

    assert len(world.revisions()) == 1 and world.applied_steps() == 40


@pytest.mark.parametrize("fail_on", ["accept", "undo"])
def test_a_failed_append_is_said_and_leaves_the_favourite_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_on: str
) -> None:
    world = World(tmp_path)
    previous = world.set_custom_favorite()
    card = world.card()
    if fail_on == "undo":
        world.loop.accept(card)
    before = world.favorite()
    rows = world.decisions()
    monkeypatch.setattr(LearningRecordWriter, "append_record", lambda self, record: False)

    with pytest.raises(acts.DecisionNotRecorded) as raised:
        if fail_on == "accept":
            world.loop.accept(card)
        else:
            world.loop.undo(rows[0].decision_id)

    assert str(raised.value).startswith("Not ")
    assert world.favorite() == before and world.decisions() == rows
    if fail_on == "accept":
        assert before == previous


@pytest.mark.parametrize("decision", [acts.NOT_NOW, acts.NEVER])
def test_a_failed_append_of_a_dismissal_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decision: str
) -> None:
    world = World(tmp_path)
    card = world.card()
    monkeypatch.setattr(LearningRecordWriter, "append_record", lambda self, record: False)

    with pytest.raises(acts.DecisionNotRecorded):
        world.loop.dismiss(card, decision)


@pytest.mark.parametrize("change", ["new evidence", "another favourite"])
def test_a_stale_card_is_refused_and_changes_nothing(tmp_path: Path, change: str) -> None:
    world = World(tmp_path)
    card = world.card()
    if change == "new evidence":
        world.append(rating_rows("exp-2"))
    else:
        world.set_custom_favorite()
    before = world.favorite()

    with pytest.raises(acts.DecisionRefused, match="changed since this card"):
        world.loop.accept(card)

    assert world.favorite() == before and world.decisions() == () and world.revisions() == []


def test_a_newer_revision_with_other_settings_is_not_made_the_recipe(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.loop.accept(world.card())
    world.loop.undo(world.decisions()[0].decision_id)
    [first] = world.revisions()
    world.store.publish_learning_profile(
        replace(first, revision=2, settings={"steps": 30}, created_at=world.store.now())
    )

    with pytest.raises(acts.DecisionRefused, match="newer revision"):
        world.loop.accept(world.card())

    assert world.favorite() is None


def test_nothing_changes_without_confirmation(tmp_path: Path) -> None:
    world = World(tmp_path)
    card = world.card()

    with pytest.raises(acts.DecisionRefused):
        acts.accept(
            world.writer,
            card,
            load=world.loop._digest,
            profiles=world.profiles,
            rating_rows=world.loop._rating_rows,
            confirmed=False,
        )
    with pytest.raises(acts.DecisionRefused):
        acts.undo(world.writer, "x", profiles=world.profiles, confirmed=False)

    assert world.favorite() is None and world.decisions() == () and world.revisions() == []


def test_undo_is_refused_once_the_favourite_moved_or_it_was_undone(tmp_path: Path) -> None:
    world = World(tmp_path)
    world.loop.accept(world.card())
    [accepted] = world.decisions()
    mine = world.set_custom_favorite()

    with pytest.raises(acts.DecisionRefused, match="no longer the one"):
        world.loop.undo(accepted.decision_id)
    assert world.favorite() == mine

    world.profiles.set_favorite(MODEL, accepted.profile)
    world.loop.undo(accepted.decision_id)
    with pytest.raises(acts.DecisionRefused, match="already undone"):
        world.loop.undo(accepted.decision_id)


# -- which cards stay hidden --------------------------------------------------------------------------------------


def _proposal(kind: str = ld.KIND_PROMPT_NOTE, fingerprint: str = "one") -> ld.Proposal:
    return ld.Proposal(
        proposal_id="prp-1",
        kind=kind,
        title="LoRA makes a difference",
        reasons=("because",),
        changes="Records that you noted it.",
        fingerprint=fingerprint,
        evidence_class=ld.CLASS_OBSERVATIONAL,
        limitation="observed",
        model="Alpha",
        factor="LoRA",
    )


@pytest.mark.parametrize(
    ("decision", "kind", "same_claim", "changed_claim"),
    [
        (acts.NOT_NOW, ld.KIND_PROMPT_NOTE, False, True),
        (acts.NEVER, ld.KIND_PROMPT_NOTE, False, False),
        (acts.ACCEPTED, ld.KIND_PROMPT_NOTE, False, True),
        (acts.ACCEPTED, ld.KIND_MAKE_DEFAULT, True, True),
        (acts.UNDONE, ld.KIND_MAKE_DEFAULT, True, True),
    ],
)
def test_what_a_recorded_act_hides(
    decision: str, kind: str, same_claim: bool, changed_claim: bool
) -> None:
    proposal = _proposal(kind)
    row = acts.ProposalDecision("d", "t", "prp-1", "one", kind, decision)

    assert bool(acts.visible_proposals([proposal], [row])) is same_claim
    changed = _proposal(kind, "two")
    assert bool(acts.visible_proposals([changed], [row])) is changed_claim


def test_noting_a_prompt_note_records_it_and_changes_no_favourite(tmp_path: Path) -> None:
    world = World(tmp_path, [])
    note = _proposal()

    outcome = acts.accept(
        world.writer,
        note,
        load=lambda: ld.Digest(proposals=(note,)),
        profiles=world.profiles,
        rating_rows=list,
        confirmed=True,
    )

    assert world.decisions() == (outcome.decision,)
    assert world.favorite() is None and world.revisions() == []
    assert outcome.decision.profile is None
    assert journal.build_journal(world.decisions(), load_profile=world.store.load) == ()


# -- the journal --------------------------------------------------------------------------------------------------


def _change(profile: Any, at: str, **fields: Any) -> acts.ProposalDecision:
    values: dict[str, Any] = {
        "decision_id": "d1",
        "timestamp": at,
        "proposal_id": "prp-1",
        "evidence_fingerprint": "one",
        "kind": ld.KIND_MAKE_DEFAULT,
        "decision": acts.ACCEPTED,
        "model": "test",
        "identity_key": "model:test",
        "profile": profile.ref,
    }
    values.update(fields)
    return acts.ProposalDecision(**values)


def _published(tmp_path: Path) -> tuple[World, Any]:
    world = World(tmp_path)
    world.loop.accept(world.card())
    return world, world.revisions()[0]


def _images(job_id: str, kept: int, deleted: int) -> list[Decision]:
    return [
        Decision(f"{job_id}-{index}", "retain" if index < kept else "discard", job_id=job_id)
        for index in range(kept + deleted)
    ]


def _recipe(created: str, steps: int, **fields: Any) -> journal.JobRecipe:
    return journal.JobRecipe("test", created, {"steps": steps}, **fields)


@pytest.mark.parametrize(
    ("before", "since", "expected"),
    [
        pytest.param(
            29, 40, "not enough yet (40 decided images since, 29 before", id="before short"
        ),
        pytest.param(
            40, 29, "not enough yet (29 decided images since, 40 before", id="since short"
        ),
        pytest.param(0, 0, "not enough yet (0 decided images since, 0 before", id="nothing yet"),
        pytest.param(30, 30, "kept 100% of 30; before, 100% of 30", id="at the floor"),
    ],
)
def test_the_keep_rate_since_needs_thirty_images_on_each_side(
    tmp_path: Path, before: int, since: int, expected: str
) -> None:
    world, profile = _published(tmp_path)
    images = _images("old", before, 0) + _images("new", since, 0)
    jobs = {
        "old": _recipe("2026-11-01T00:00:00", 30),
        "new": _recipe("2026-12-02T00:00:00", 40),
    }

    [entry] = journal.build_journal(
        [_change(profile, "2026-12-01T00:00:00")],
        load_profile=world.store.load,
        images=images,
        jobs=jobs,
    )

    assert expected in entry.keep.text
    assert "controlled finding, 12 saved ratings in 1 experiment(s)" in entry.because


def test_only_jobs_that_used_the_recipe_count_as_since(tmp_path: Path) -> None:
    world, profile = _published(tmp_path)
    used = (KIND_LEARNING, profile.profile_id, profile.revision)
    jobs = {
        "before": _recipe("2026-11-01T00:00:00", 40),
        "recorded": _recipe("2026-12-02T00:00:00", 25, recorded=used),
        "replaced": _recipe("2026-12-02T00:00:00", 40, recorded=used, replaced=True),
        "other-profile": _recipe("2026-12-02T00:00:00", 40, recorded=("custom", "x", 1)),
        "matched": _recipe("2026-12-02T00:00:00", 40),
        "other-settings": _recipe("2026-12-02T00:00:00", 30),
        "other-model": journal.JobRecipe("else", "2026-12-02T00:00:00", {"steps": 40}),
        "after-undo": _recipe("2026-12-20T00:00:00", 40),
    }
    images = [image for job in jobs for image in _images(job, 1, 0)]
    images.append(Decision("clip", "retain", job_id="matched", video=True))
    changes = [
        _change(profile, "2026-12-01T00:00:00"),
        _change(
            profile, "2026-12-10T00:00:00", decision_id="d2", decision=acts.UNDONE, undoes="d1"
        ),
    ]

    _undone, entry = journal.build_journal(
        changes, load_profile=world.store.load, images=images, jobs=jobs
    )

    assert (entry.keep.before.decided, entry.keep.since.decided) == (1, 2)
    assert (entry.keep.recorded_jobs, entry.keep.matched_jobs) == (1, 1)
    assert "1 job(s) recorded this recipe, 1 matched" in entry.keep.text


def test_the_journal_reads_what_a_batch_job_recorded(tmp_path: Path) -> None:
    """Design 6.2: a packs x models batch stores the recipe it applied; other jobs store no profile."""

    record = make_pipeline_njr(
        job_id="j", stage_chain=[make_stage_config(model=MODEL, steps=40, cfg_scale=7.0)]
    )
    ref = {"kind": KIND_LEARNING, "profile_id": "learning-abc", "revision": 2}
    request = batches.BatchRequest("night", ("pack",), (MODEL,))
    used = ModelSettings(MODEL, SOURCE_RECIPE)
    cell = batches.BatchCell("pack", "Pack", MODEL, records=(record,), settings=used)
    plan = batches.build_plan(request, [cell], recipes={MODEL: ModelRecipe(MODEL, ref, "L")})

    [stamped] = batches.stamp_batch(plan, "batch-1")

    read = journal.job_recipe({"normalized_job": stamped.to_dict()}, "2026-12-01T10:11:12.5")
    assert read.recorded == (KIND_LEARNING, "learning-abc", 2) and not read.replaced
    assert read.settings["steps"] == 40 and read.created == "2026-12-01T10:11:12"
    alone = journal.job_recipe({"normalized_job": record.to_dict()}, "2026-12-01T10:11:12")
    assert alone.recorded is None


def test_phone_pack_runs_do_not_read_a_favourite() -> None:
    """Design 6.5-3: the journal's scope sentence stays true only while this does."""

    import src.app.phone_control.run_pack as run_pack
    import src.app.site_phone_preview_host as preview_host

    for module in (run_pack, preview_host):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for name in ("plan_for_model", "favorite", "generation_profiles", "resolve_recipe"):
            assert name not in source, (module.__name__, name)
    assert "Phone pack runs do not read it" in journal.SCOPE_TEXT


# -- the whole loop, desktop half (design section 7, acceptance 3-6) ----------------------------------------------


def test_accept_journal_and_undo_through_the_real_sources(tmp_path: Path) -> None:
    world = World(tmp_path)
    repository = JobRepository(world.database)
    repository.record_job_submission(_job("old", 30, datetime(2020, 1, 1)))
    repository.record_job_submission(_job("new", 40, datetime(2099, 1, 1)))
    world.append(_decision_rows("old", 20, 20) + _decision_rows("new", 5, 0))
    engine = RecommendationEngine(world.records)

    def read_by_engine() -> list[dict[str, Any]]:
        # Without the clock: the fixture's rating rows have no timestamp, so the engine uses "now".
        rows = engine._score_records(engine._load_records())
        return [{k: v for k, v in row.items() if k != "timestamp"} for row in rows]

    scored = read_by_engine()
    analytics = len(LearningAnalytics(world.writer)._read_all_records())

    world.loop.accept(world.card())  # 3. the picker's plan is the new profile
    assert world.applied_steps() == 40

    [entry] = world.loop.load().journal  # 4. the journal shows it, with nothing to compare yet
    assert "recipe became Learned steps=40" in entry.headline
    assert "not enough yet (5 decided images since, 40 before" in entry.keep.text
    assert "1 matched by model, date and equal settings" in entry.keep.text

    world.loop.undo(entry.decision_id)  # 5.
    assert world.favorite() is None

    # 6. the loop's rows are not evidence, and no observational row is controlled evidence
    assert PROPOSAL_DECISION_KIND in world.records.read_text(encoding="utf-8")
    after = read_by_engine()
    assert after == scored
    assert {r["record_kind"] for r in after if r["controlled_complete"]} == {
        "learning_experiment_rating"
    }
    assert any(r["record_kind"] == "review_disposition" for r in after)
    assert len(LearningAnalytics(world.writer)._read_all_records()) == analytics
    assert sorted(job.job_id for job in repository.list_jobs()) == ["new", "old"]  # none added
    repository.close()


def test_loading_the_panes_writes_nothing(tmp_path: Path) -> None:
    world = World(tmp_path)
    text = world.records.read_bytes()

    view = world.loop.load()

    assert view.journal == () and view.proposals
    assert world.records.read_bytes() == text and world.favorite() is None
    assert not world.database.exists() and world.revisions() == []


def test_the_loop_reaches_no_queue_service_runner_or_pack_writer() -> None:
    """Nothing here admits a job: LOOP-2 has no Test it."""

    from src.gui.controllers import learning_loop_loader
    from src.gui.views import learning_loop_panes

    for module in (acts, journal, learning_loop_loader, learning_loop_panes):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = {
            name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for name in [node.module or "", *(alias.name for alias in node.names)]
        }
        for banned in (
            "src.queue.job_service",
            "JobService",
            "src.pipeline",
            "src.controller",
            "recommendation_engine",
            "prompt_pack",
        ):
            assert not [name for name in imported if banned in name], (module.__name__, banned)


def test_a_model_level_test_card_without_a_start_picture_is_hidden_and_counted(
    tmp_path, monkeypatch
):
    from src.learning.decision_rates import FACTOR_MODEL

    world = World(tmp_path)
    card = ld.Proposal(
        proposal_id="prp-" + "e" * 16,
        kind=ld.KIND_TEST_THIS,
        title="Test the model",
        reasons=("observed",),
        changes="",
        fingerprint="g" * 24,
        evidence_class="observational",
        limitation="",
        model=MODEL,
        factor=FACTOR_MODEL,
    )
    monkeypatch.setattr(LearningLoop, "_digest", lambda _self: ld.Digest(proposals=(card,)))

    world.loop.start_check = lambda _p: []
    view = world.loop.load()
    assert card not in view.proposals and view.no_start == 1
    world.loop.start_check = lambda _p: ["one picture"]
    assert card in world.loop.load().proposals
    world.loop.start_check = (
        lambda _p: None
    )  # not known: offered, the test says why if it cannot run
    assert card in world.loop.load().proposals


def test_restore_hidden_shows_the_cards_put_aside_again(tmp_path):
    world = World(tmp_path)
    card = world.card()
    world.loop.dismiss(card, acts.NOT_NOW)
    assert world.loop.load().hidden == 1 and card not in world.loop.load().proposals

    message = world.loop.restore_hidden()

    assert "shown again" in message
    view = world.loop.load()
    assert view.hidden == 0 and card in view.proposals
    with pytest.raises(acts.DecisionRefused):
        world.loop.restore_hidden()
