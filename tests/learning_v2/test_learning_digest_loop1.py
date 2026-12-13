"""LEARN-LOOP LOOP-1: the digest and its proposals (hermetic, table driven; no backend, model, GPU or network)."""

from __future__ import annotations

import ast
import hashlib
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from src.generation_profiles.contract import ProfileRef
from src.learning import learning_digest as ld
from src.learning.decision_rates import (
    FACTOR_CFG,
    FACTOR_EMBEDDING,
    FACTOR_LORA,
    FACTOR_MODEL,
    FACTOR_PACK,
    FACTOR_SAMPLER,
    FACTOR_STEPS,
    Decision,
    JobFacts,
    build_report,
    job_facts,
    matched_model_rows,
)
from src.learning.experiment_store import LearningExperimentStore
from src.learning.intelligence_contracts import (
    ACTION_RUN_EXPERIMENT,
    ELIGIBILITY_READY,
    NextAction,
    NextActionSet,
)
from src.queue.job_model import Job
from src.queue.job_repository import JobRepository
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config
from tests.learning_v2.intelligence_fixtures_830 import (
    MODEL,
    publication_service,
    rating_rows,
    write_log,
)
from tests.learning_v2.test_experiment_outcome_870 import payload, rate

SLOT = "Slot: pose"
OBSERVATIONAL_KINDS = {ld.KIND_TEST_THIS, ld.KIND_PROMPT_NOTE}


# -- builders -----------------------------------------------------------------------------------------------------


class Evidence:
    """Decisions and the job facts they join to; one job per (model, factors, batch, pack row)."""

    def __init__(self) -> None:
        self.decisions: list[Decision] = []
        self.facts: dict[str, JobFacts] = {}
        self._count = 0

    def add(
        self,
        model: str,
        kept: int,
        deleted: int,
        *,
        factors: dict[str, tuple[str, ...]] | None = None,
        batch: str = "",
        pack_row: str = "",
        video: bool = False,
    ) -> Evidence:
        self._count += 1
        job = f"job-{self._count}"
        self.facts[job] = JobFacts(
            model=model.lower(),
            model_name=model,
            factors=factors or {},
            batch_id=batch,
            pack_row=pack_row,
        )
        for index in range(kept + deleted):
            self.decisions.append(
                Decision(
                    f"{job}-{index:04d}",
                    "retain" if index < kept else "discard",
                    job_id=job,
                    video=video,
                )
            )
        return self

    def inputs(self, **changes: Any) -> ld.DigestInputs:
        base = ld.DigestInputs(
            report=build_report(self.decisions, self.facts),
            matched=matched_model_rows(self.decisions, self.facts),
        )
        return replace(base, **changes)


def _two_options(factor: str, low: str, high: str) -> Evidence:
    """One model whose ``high`` option is kept far more than its ``low`` option."""

    return (
        Evidence()
        .add("Alpha", 40, 60, factors={factor: (low,)})
        .add("Alpha", 90, 10, factors={factor: (high,)})
    )


def _two_models(batch: str = "b1") -> Evidence:
    """Alpha is kept far more than Beta on the same batch and pack row."""

    return (
        Evidence()
        .add("Alpha", 90, 10, batch=batch, pack_row="pack#0")
        .add("Beta", 50, 50, batch=batch, pack_row="pack#0")
    )


def _kinds(digest: ld.Digest) -> list[str]:
    return [proposal.kind for proposal in digest.proposals]


def _by(digest: ld.Digest, kind: str, model: str = "") -> list[ld.Proposal]:
    return [p for p in digest.proposals if p.kind == kind and (not model or p.model == model)]


# -- observational evidence only ever asks for a test or a note ---------------------------------------------------


@pytest.mark.parametrize(
    ("factor", "values", "kind"),
    [
        (FACTOR_CFG, ("5", "7"), ld.KIND_TEST_THIS),
        (FACTOR_STEPS, ("20", "30"), ld.KIND_TEST_THIS),
        (FACTOR_SAMPLER, ("Euler", "DPM++ 2M / Karras"), ld.KIND_TEST_THIS),
        (FACTOR_LORA, ("detail @ 0.4", "detail @ 0.8"), ld.KIND_PROMPT_NOTE),
        (FACTOR_EMBEDDING, ("good @ 1", "good @ 1.2"), ld.KIND_PROMPT_NOTE),
        (FACTOR_PACK, ("Pack A", "Pack B"), ld.KIND_PROMPT_NOTE),
        (SLOT, ("sitting", "standing"), ld.KIND_PROMPT_NOTE),
    ],
)
def test_an_observational_difference_is_only_a_test_or_a_note(
    factor: str, values: tuple[str, str], kind: str
) -> None:
    digest = ld.build_digest(_two_options(factor, *values).inputs())

    [proposal] = digest.proposals
    assert (proposal.kind, proposal.model, proposal.factor) == (kind, "Alpha", factor)
    assert proposal.evidence_class == ld.CLASS_OBSERVATIONAL
    assert proposal.limitation and set(proposal.targets) == set(values)
    assert (proposal.settings, proposal.profile, proposal.identity_key) == ((), None, "")
    assert {f.finding_id for f in digest.findings} >= set(proposal.finding_ids)


def test_a_model_difference_is_a_test_and_never_a_default() -> None:
    digest = ld.build_digest(_two_models().inputs())

    assert set(_kinds(digest)) == {ld.KIND_TEST_THIS}
    assert {p.model for p in digest.proposals} == {"Alpha", "Beta"}
    assert all(
        p.factor == FACTOR_MODEL and ld.MATCH_HOLDS in p.reasons[0].lower()
        for p in digest.proposals
    )


def test_thin_or_equal_evidence_proposes_nothing() -> None:
    thin = Evidence().add("Alpha", 0, 29, factors={FACTOR_CFG: ("5",)}).add("Alpha", 29, 0)
    equal = (
        Evidence()
        .add("Alpha", 80, 20, factors={FACTOR_CFG: ("5",)})
        .add("Alpha", 80, 20, factors={FACTOR_CFG: ("7",)})
    )

    for evidence in (thin, equal):
        assert ld.build_digest(evidence.inputs()).proposals == ()


def test_a_reason_share_alone_is_a_finding_without_a_card() -> None:
    # Same keep rate for both options, different delete reasons.
    evidence = (
        Evidence()
        .add("Alpha", 50, 50, factors={FACTOR_CFG: ("5",)})
        .add("Alpha", 50, 50, factors={FACTOR_CFG: ("7",)})
    )
    decisions = [
        replace(d, reasons=("hands",) if d.job_id == "job-1" else ("face",))
        if d.disposition == "discard"
        else d
        for d in evidence.decisions
    ]
    evidence.decisions = decisions

    digest = ld.build_digest(evidence.inputs())

    assert digest.proposals == ()
    assert any("hands" in finding.statement for finding in digest.findings)


# -- matching -----------------------------------------------------------------------------------------------------


def _pack_mix(shared_alpha: tuple[int, int], shared_beta: tuple[int, int]) -> Evidence:
    """Alpha was also queued alone with an easy pack and Beta alone with a hard one; they share one pack row."""

    return (
        Evidence()
        .add("Alpha", 285, 15, batch="easy", pack_row="easy#0")
        .add("Beta", 90, 210, batch="hard", pack_row="hard#0")
        .add("Alpha", *shared_alpha, batch="both", pack_row="shared#0")
        .add("Beta", *shared_beta, batch="both", pack_row="shared#0")
    )


@pytest.mark.parametrize(
    ("evidence", "state", "tests"),
    [
        pytest.param(_pack_mix((60, 40), (60, 40)), ld.MATCH_VANISHES, 0, id="pack-mix artefact"),
        pytest.param(_pack_mix((90, 10), (40, 60)), ld.MATCH_HOLDS, 2, id="holds when matched"),
        pytest.param(_pack_mix((9, 1), (4, 6)), ld.MATCH_UNTESTED, 2, id="too few matched"),
        pytest.param(
            Evidence().add("Alpha", 90, 10).add("Beta", 40, 60),
            ld.MATCH_UNTESTED,
            2,
            id="no batch",
        ),
    ],
)
def test_matching_decides_whether_a_model_difference_is_worth_testing(
    evidence: Evidence, state: str, tests: int
) -> None:
    inputs = evidence.inputs()
    assert all(row.signals for row in inputs.report.models)  # unmatched, they differ

    digest = ld.build_digest(inputs)

    assert len(_by(digest, ld.KIND_TEST_THIS)) == tests
    stated = [f for f in digest.findings if f.factor == FACTOR_MODEL]
    assert len(stated) == 2 and all(state in f.statement.lower() for f in stated)


def test_matched_rows_count_a_model_only_where_a_rival_appears() -> None:
    evidence = (
        _pack_mix((60, 40), (50, 50))
        .add("Alpha", 30, 0, batch="both", pack_row="shared#1")  # Beta never made this row
        .add("Alpha", 5, 5, batch="other", pack_row="shared#0")  # same pack row, another batch
        .add("Beta", 3, 0, batch="both", pack_row="shared#0", video=True)
    )

    rows = {row.option: row for row in matched_model_rows(evidence.decisions, evidence.facts)}

    assert (rows["Alpha"].counts.kept, rows["Alpha"].counts.deleted) == (60, 40)
    assert (rows["Alpha"].rest.kept, rows["Alpha"].rest.deleted) == (50, 50)
    assert (rows["Beta"].counts.kept, rows["Beta"].rest.kept) == (50, 60)


def test_job_facts_name_the_pack_row_of_a_prompt_pack_job() -> None:
    def snapshot(**overrides: Any) -> dict[str, Any]:
        record = make_pipeline_njr(stage_chain=[make_stage_config(model="alpha")], **overrides)
        return {"normalized_job": record.to_dict()}

    packed = snapshot(prompt_pack_id="pack-a", prompt_pack_name="A", prompt_pack_row_index=2)

    assert job_facts(packed).pack_row == "pack-a#2"
    assert job_facts(snapshot()).pack_row == ""


def test_a_finding_carries_its_value_without_changing_what_it_says(tmp_path: Path) -> None:
    """PHONE-AI-RESULTS: two data fields. Ids, fingerprints, statements and cards are those of before them."""

    observed = ld.build_digest(_two_options(FACTOR_STEPS, "20", "30").inputs())

    assert [(f.finding_id, f.fingerprint, f.statement) for f in observed.findings] == [
        (
            "fnd-cbd56ee9869097a6",
            "e3757818650d667a577cab40",
            "Alpha, Steps 20: kept 40% of 100; kept -50 pts (-62 to -34).",
        ),
        (
            "fnd-b7cb66fa7dc9f1ee",
            "18bb584726da7b3d57ee0111",
            "Alpha, Steps 30: kept 90% of 100; kept +50 pts (+34 to +62).",
        ),
    ]
    assert [(p.proposal_id, p.fingerprint) for p in observed.proposals] == [
        ("prp-ed7e014793b0085f", "05d6080a5682e3351d7a2c80")
    ]
    assert [(f.value, f.signals) for f in observed.findings] == [
        ("20", (("kept", -1),)),
        ("30", (("kept", 1),)),
    ]

    _service, publication = _controlled(tmp_path, rating_rows("exp-1"))
    tested = ld.build_digest(_model_inputs(Evidence(), publication))
    [finding] = tested.findings
    assert (finding.finding_id, finding.fingerprint) == (
        "fnd-4e96c63c52d1f924",
        "c9b28058f8a8741a8c3e5f08",
    )
    assert [(p.proposal_id, p.fingerprint) for p in tested.proposals] == [
        ("prp-31dd9a6e219f656c", "c33ca6e2ff271b6b0ff1c430")
    ]
    assert (finding.value, finding.signals) == (40, (("rated", 1),))

    named = ld.build_digest(_two_options(FACTOR_LORA, "a @ 1", "b @ 1").inputs())
    assert all(f.value is None and f.signals == () for f in named.findings)


# -- controlled evidence ------------------------------------------------------------------------------------------


def _controlled(tmp_path: Path, rows: list[dict[str, Any]]) -> tuple[Any, Any]:
    service = publication_service(tmp_path)
    return service, service.evaluate(rows, MODEL)


def _model_inputs(
    evidence: Evidence,
    publication: Any,
    *,
    favorite: ProfileRef | None = None,
    actions: NextActionSet | None = None,
) -> ld.DigestInputs:
    return evidence.inputs(models={"test": ld.ModelEvidence(MODEL, publication, favorite, actions)})


@pytest.mark.parametrize(
    ("published", "favorite", "card"),
    [
        pytest.param(False, "none", True, id="publishable: publish and favourite"),
        pytest.param(True, "none", True, id="published, not the recipe"),
        pytest.param(True, "custom", True, id="published, another recipe is favourite"),
        pytest.param(True, "published", False, id="already the recipe"),
    ],
)
def test_a_controlled_finding_gives_make_default_unless_it_is_the_recipe(
    tmp_path: Path, published: bool, favorite: str, card: bool
) -> None:
    rows = rating_rows("exp-1")
    service, proposal = _controlled(tmp_path, rows)
    assert proposal.ready
    profile = None
    if published:
        profile = service.publish(proposal, rows, MODEL, name="Steps", confirmed=True)
        proposal = service.evaluate(rows, MODEL)
    chosen = {
        "none": None,
        "custom": ProfileRef("custom", "custom-mine", None),
        "published": ProfileRef("learning", profile.profile_id, None) if profile else None,
    }[favorite]

    digest = ld.build_digest(_model_inputs(Evidence(), proposal, favorite=chosen))

    assert _kinds(digest) == ([ld.KIND_MAKE_DEFAULT] if card else [])
    assert [f.evidence_class for f in digest.findings] == [ld.CLASS_CONTROLLED]
    if card:
        [made] = digest.proposals
        assert made.settings == (("steps", 40),)
        assert made.profile == (profile.ref if profile else None)
        assert made.previous_favorite == chosen
        assert made.identity_key == proposal.model.key
        assert made.evidence_class == ld.CLASS_CONTROLLED


def test_thin_controlled_ratings_give_no_default(tmp_path: Path) -> None:
    _service, proposal = _controlled(tmp_path, rating_rows("exp-1", per_value=1))

    assert not proposal.ready
    assert ld.build_digest(_model_inputs(Evidence(), proposal)).proposals == ()


def test_a_controlled_finding_replaces_the_observational_test_of_that_setting(
    tmp_path: Path,
) -> None:
    _service, proposal = _controlled(tmp_path, rating_rows("exp-1"))
    evidence = (
        Evidence()
        .add("Test", 40, 60, factors={FACTOR_STEPS: ("30",), FACTOR_CFG: ("5",)})
        .add("Test", 90, 10, factors={FACTOR_STEPS: ("40",), FACTOR_CFG: ("7",)})
    )

    digest = ld.build_digest(_model_inputs(evidence, proposal))

    assert [(p.kind, p.factor) for p in digest.proposals] == [
        (ld.KIND_MAKE_DEFAULT, "recipe"),
        (ld.KIND_TEST_THIS, FACTOR_CFG),  # Steps already has a controlled finding
    ]
    assert digest.proposals[0].uses == 200


def _run_action(images: int) -> NextActionSet:
    action = NextAction(
        action_id=f"act-{images}",
        kind=ACTION_RUN_EXPERIMENT,
        target_id="proposal",
        purpose=f"Test steps alternatives with {images} controlled images.",
        reasons=(),
        reason_codes=(),
        addresses="",
        addresses_code="",
        eligibility=ELIGIBILITY_READY,
        blockers=(),
        workflow="proposed_experiments",
        workload=(("images_to_generate", images),),
        context_fingerprint="x",
        confirmation="",
    )
    return NextActionSet("x", (action,))


@pytest.mark.parametrize(("images", "attached"), [(12, True), (16, True), (24, False)])
def test_a_model_test_names_a_suggested_experiment_only_when_it_is_small(
    images: int, attached: bool
) -> None:
    inputs = _two_models().inputs(
        models={"alpha": ld.ModelEvidence("Alpha", actions=_run_action(images))}
    )

    [proposal] = _by(ld.build_digest(inputs), ld.KIND_TEST_THIS, "Alpha")

    assert proposal.images == (images if attached else None)
    assert proposal.action_id == (f"act-{images}" if attached else "")


# -- experiments --------------------------------------------------------------------------------------------------


def _entry(experiment_id: str, data: dict[str, Any], ratings: dict[str, int]) -> ld.ExperimentEntry:
    from src.learning.experiment_outcome import closure_blocker, derive_outcome

    return ld.ExperimentEntry(
        experiment_id,
        experiment_id,
        derive_outcome(data, ratings),
        not closure_blocker(data),
    )


@pytest.mark.parametrize(
    ("study", "status", "rated", "closed", "offered"),
    [
        pytest.param("controlled_variable", "completed", False, False, True, id="unrated"),
        pytest.param("controlled_variable", "completed", True, False, True, id="left open"),
        pytest.param("lora_composition", "completed", False, False, True, id="local study"),
        pytest.param("controlled_variable", "completed", False, True, False, id="closed"),
        pytest.param("controlled_variable", "running", False, False, False, id="still running"),
        pytest.param("model_comparison", "completed", False, False, False, id="model comparison"),
        pytest.param("prompt_model_matrix", "completed", False, False, False, id="matrix"),
    ],
)
def test_only_ended_open_experiments_are_offered_to_finish_or_close(
    study: str, status: str, rated: bool, closed: bool, offered: bool
) -> None:
    closure = {"closed_at": "2026-11-30", "evidence_fingerprint": "x"} if closed else None
    data = payload(study, ["a", "b"], status=status, closure=closure, per=3)
    entry = _entry("exp-1", data, rate(data, lambda vi, i: 5 - vi) if rated else {})

    digest = ld.build_digest(Evidence().inputs(experiments=(entry,)))

    assert _kinds(digest) == ([ld.KIND_FINISH_OR_CLOSE] if offered else [])
    if offered:
        assert digest.proposals[0].targets == ("exp-1",)
    if study in ("model_comparison", "prompt_model_matrix"):
        assert [f.evidence_class for f in digest.findings] == [ld.CLASS_ENVELOPE]


def test_video_decisions_are_listed_and_propose_nothing() -> None:
    evidence = (
        Evidence()
        .add("Alpha", 90, 10, factors={FACTOR_CFG: ("7",)}, video=True)
        .add("Alpha", 10, 90, factors={FACTOR_CFG: ("5",)}, video=True)
        .add("Beta", 10, 90, video=True)
    )

    digest = ld.build_digest(evidence.inputs())

    assert digest.proposals == ()
    assert digest.findings and {f.evidence_class for f in digest.findings} == {ld.CLASS_VIDEO}


# -- ranking and fingerprints -------------------------------------------------------------------------------------


def test_proposals_are_ranked_by_kind_then_use_and_three_are_shown(tmp_path: Path) -> None:
    _service, publication = _controlled(tmp_path, rating_rows("exp-1"))
    evidence = (
        Evidence()
        .add("Busy", 40, 160, factors={FACTOR_CFG: ("5",), FACTOR_PACK: ("A",)})
        .add("Busy", 180, 20, factors={FACTOR_CFG: ("7",), FACTOR_PACK: ("B",)})
        .add("Quiet", 20, 80, factors={FACTOR_CFG: ("5",)})
        .add("Quiet", 90, 10, factors={FACTOR_CFG: ("7",)})
    )
    data = payload("controlled_variable", [20, 30])
    inputs = _model_inputs(evidence, publication)
    inputs = replace(inputs, experiments=(_entry("exp-9", data, {}),))

    digest = ld.build_digest(inputs)

    assert [(p.kind, p.model) for p in digest.proposals] == [
        (ld.KIND_FINISH_OR_CLOSE, ""),
        (ld.KIND_MAKE_DEFAULT, MODEL),
        (ld.KIND_TEST_THIS, "Busy"),
        (ld.KIND_TEST_THIS, "Quiet"),
        (ld.KIND_PROMPT_NOTE, "Busy"),
    ]
    assert len(digest.cards) == ld.CARD_LIMIT and digest.cards + digest.more == digest.proposals


@pytest.mark.parametrize(
    ("changed", "same_claim"),
    [
        pytest.param((("5", 40, 60), ("7", 90, 10)), True, id="same evidence, other order"),
        pytest.param((("5", 45, 70), ("7", 99, 11)), True, id="more decisions, same claim"),
        pytest.param((("5", 90, 10), ("7", 40, 60)), False, id="the other way round"),
    ],
)
def test_fingerprints_follow_the_claim_and_ids_stay_stable(
    changed: tuple[tuple[str, int, int], ...], same_claim: bool
) -> None:
    first = ld.build_digest(_two_options(FACTOR_CFG, "5", "7").inputs())
    evidence = Evidence()
    for value, kept, deleted in changed:
        evidence.add("Alpha", kept, deleted, factors={FACTOR_CFG: (value,)})
    evidence.decisions.reverse()

    second = ld.build_digest(evidence.inputs())

    assert [p.proposal_id for p in first.proposals] == [p.proposal_id for p in second.proposals]
    assert (first.proposals[0].fingerprint == second.proposals[0].fingerprint) is same_claim
    # A finding's fingerprint follows its evidence, so it changes with any count.
    assert (first.findings == second.findings) is (changed == (("5", 40, 60), ("7", 90, 10)))


def test_new_controlled_evidence_changes_the_default_cards_fingerprint(tmp_path: Path) -> None:
    prints = []
    for rows in (rating_rows("exp-1"), rating_rows("exp-1") + rating_rows("exp-2")):
        _service, publication = _controlled(tmp_path, rows)
        [card] = ld.build_digest(_model_inputs(Evidence(), publication)).proposals
        prints.append((card.proposal_id, card.fingerprint))

    assert prints[0][0] == prints[1][0] and prints[0][1] != prints[1][1]


# -- loading: reads only ------------------------------------------------------------------------------------------


def _job(job_id: str, steps: int, cfg: float) -> Job:
    record = make_pipeline_njr(
        job_id=job_id,
        stage_chain=[make_stage_config(model=MODEL, steps=steps, cfg_scale=cfg)],
        prompt_pack_id="pack-a",
        prompt_pack_name="Pack A",
        prompt_pack_row_index=0,
    )
    job = Job(job_id=job_id, snapshot={"normalized_job": record.to_dict()})
    job._normalized_record = record  # type: ignore[attr-defined]
    return job


def _decision_rows(job_id: str, kept: int, deleted: int) -> list[dict[str, Any]]:
    return [
        {
            "primary_model": MODEL,
            "metadata": {
                "record_kind": "review_disposition",
                "artifact_sha256": f"{job_id}-{index}",
                "review_disposition": "retain" if index < kept else "discard",
                "image_path": f"C:/out/{job_id}-{index}.png",
                "source_job_id": job_id,
            },
        }
        for index in range(kept + deleted)
    ]


def _tree(root: Path) -> dict[str, tuple[int, str]]:
    """Every file with its time and bytes, except SQLite's ``-shm`` index, which any WAL reader updates."""

    return {
        path.relative_to(root).as_posix(): (
            (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
            if path.is_file()
            else (0, "dir")
        )
        for path in sorted(root.rglob("*"))
        if not path.name.endswith("-shm")
    }


def test_loading_the_digest_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database = tmp_path / "jobs.sqlite3"
    repository = JobRepository(database)
    for job in (_job("low", 30, 5.0), _job("high", 30, 7.0)):
        repository.record_job_submission(job)
    # The repository stays open, as it does while the app runs.
    store = LearningExperimentStore(tmp_path / "experiments")
    data = payload("controlled_variable", [20, 30], experiment_id="open-1")
    store.save_session(display_name="Open", experiment_id="open-1", payload=data)
    records = write_log(
        tmp_path / "learning_records.jsonl",
        _decision_rows("low", 40, 60) + _decision_rows("high", 90, 10) + rating_rows("exp-1"),
    )
    service = publication_service(tmp_path)

    opened: list[str] = []
    connect = sqlite3.connect

    def spy(database_: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        opened.append(str(database_))
        return connect(database_, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", spy)
    before = _tree(tmp_path)

    digest = ld.load_digest(
        records,
        lambda ids: JobRepository.read_snapshots_for_jobs(database, ids),
        experiments_root=tmp_path / "experiments",
        publication_service=service,
        next_actions_for=lambda _name: None,
    )

    assert _tree(tmp_path) == before
    repository.close()
    assert opened and all(uri.endswith("?mode=ro") for uri in opened)
    assert digest.problems == ()
    assert [(p.kind, p.factor) for p in digest.proposals] == [
        (ld.KIND_FINISH_OR_CLOSE, ""),
        (ld.KIND_MAKE_DEFAULT, "recipe"),
        (ld.KIND_TEST_THIS, FACTOR_CFG),
    ]


def test_loading_creates_no_folder_for_missing_sources(tmp_path: Path) -> None:
    digest = ld.load_digest(
        tmp_path / "learning_records.jsonl",
        lambda _ids: {},
        experiments_root=tmp_path / "experiments",
    )

    assert digest == ld.Digest()
    assert list(tmp_path.iterdir()) == []


def test_the_digest_reaches_no_queue_runner_engine_or_writer() -> None:
    tree = ast.parse(Path(ld.__file__).read_text(encoding="utf-8"))
    imported = {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for name in [node.module or "", *(alias.name for alias in node.names)]
    }
    for banned in (
        "src.queue",
        "src.controller",
        "src.pipeline",
        "src.gui",
        "recommendation_engine",
        "JobService",
        "LearningRecordWriter",
    ):
        assert not any(banned in name for name in imported), banned
