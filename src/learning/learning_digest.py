"""LEARN-LOOP LOOP-1: the Learning Digest - findings and ranked proposals over the existing readers.

Design: ``docs/work_packages/LEARN-LOOP_closing_the_loop_design.md`` section 6.1. The digest is **derived**: it is
re-derived every time and never stored. It writes nothing, changes no setting, submits no job and calls no backend or
model. It adds no evidence rule or threshold; it composes ``decision_rates``, ``stage_picks``, ``experiment_outcome``,
``profile_publication`` and ``next_actions``.

Every finding carries its evidence class, a fingerprint of the evidence it rests on and a limitation. The classes are
never pooled, and they limit what a proposal may be:

* ``observational`` (what the owner keeps) gives only ``test_this`` or ``prompt_note``, never a default (owner
  decision OD-L1);
* ``make_default`` comes only from controlled evidence, by the publication rule unchanged;
* ``envelope`` (Model Comparison, Prompt x Model Matrix) and ``video`` are listed and propose nothing.

``build_digest`` is pure over loaded inputs. ``load_digest`` is the only part that reads, and belongs on a worker.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from src.generation_profiles.contract import KIND_LEARNING, GenerationProfile, ProfileRef
from src.learning import clip_pair_tables as pair_tables
from src.learning import clip_review_tallies as clip_tallies
from src.learning import decision_rates as rates
from src.learning import study_catalog
from src.learning.experiment_outcome import (
    OUTCOME_AWAITING_EXECUTION,
    OUTCOME_AWAITING_RATINGS,
    ExperimentOutcome,
    closure_blocker,
)
from src.learning.experiment_store import LearningExperimentStore
from src.learning.intelligence_contracts import (
    ACTION_REPEAT_EXPERIMENT,
    ACTION_RUN_EXPERIMENT,
    NextAction,
    NextActionSet,
    digest,
)
from src.learning.intelligence_sources import read_rating_log
from src.learning.library_status import library_outcomes, ratings_by_experiment
from src.learning.profile_publication import LIMITATION as CONTROLLED_LIMITATION
from src.learning.profile_publication import ProfilePublicationService, PublicationProposal
from src.learning.sitting_outcomes import SittingOutcome, describe, read_outcomes
from src.learning.stage_picks import StagePickReport, read_stage_picks
from src.utils.checkpoint_identity import checkpoint_key
from src.utils.experiment_snapshot_ref import SnapshotLookup
from src.utils.part_times import part

logger = logging.getLogger(__name__)

CLASS_CONTROLLED = "controlled"
CLASS_OBSERVATIONAL = "observational"
CLASS_ENVELOPE = "envelope"
CLASS_VIDEO = "video"
#: LEARN-LOOP LOOP-4: what a rated blind sitting of pictures showed (a video sitting is ``video``).
CLASS_BLIND_SITTING = "blind_sitting"

KIND_TEST_THIS = "test_this"
KIND_MAKE_DEFAULT = "make_default"
KIND_PROMPT_NOTE = "prompt_note"
KIND_FINISH_OR_CLOSE = "finish_or_close"
#: Ranking order: finish generated work, make a default from controlled evidence, run a test, read a note.
KINDS = (KIND_FINISH_OR_CLOSE, KIND_MAKE_DEFAULT, KIND_TEST_THIS, KIND_PROMPT_NOTE)

#: How many proposals show before "More".
CARD_LIMIT = 3
#: A suggested test is a sitting of at most this many pictures (owner decision OD-3, 2026-11-30).
MAX_TEST_IMAGES = 16

#: What matching a model signal within the same batch and PromptPack row showed.
MATCH_HOLDS = "holds when matched"
MATCH_VANISHES = "depends on what was queued"
MATCH_UNTESTED = "not enough matched pictures to check"

OBSERVED_LIMITATION = (
    "From Keep and Delete decisions, not a controlled test: packs, models and days are mixed, so this "
    "describes what was kept, not why. It cannot set a default."
)
STAGE_PICK_LIMITATION = "Which version was kept, not a controlled comparison of the stages."
ENVELOPE_LIMITATION = (
    "A preference under each frozen envelope; it names no winner and sets nothing."
)
EXPLORATORY_LIMITATION = "Descriptive only; it names no winner."
LOCAL_LIMITATION = "It holds inside this experiment only and sets nothing."
VIDEO_LIMITATION = "Clip counts with no significance rule; video evidence stays separate."
CLIP_REVIEW_LIMITATION = clip_tallies.LIMITATION
SITTING_LIMITATION = (
    "Counts from one rated blind sitting, with no significance rule. It names no default and feeds no "
    "recommendation; a default changes only by the owner's decision."
)
FINISH_LIMITATION = (
    "Read from the saved sessions. A session saved while its jobs were still queued counts as not "
    "finished until it is opened."
)

#: Recipe factors: the setting a controlled finding would cover, and the phone test variable.
_RECIPE_FACTORS = {
    rates.FACTOR_SAMPLER: ("sampler_name", "Sampler"),
    rates.FACTOR_STEPS: ("steps", "Steps"),
    rates.FACTOR_CFG: ("cfg_scale", "CFG Scale"),
}
#: A controlled finding carries its value only for these: a VAE is a file name, so it does not.
_VALUE_SETTINGS = ("sampler_name", "scheduler", "steps", "cfg_scale")
_PROMPT_FACTORS = (rates.FACTOR_LORA, rates.FACTOR_EMBEDDING, rates.FACTOR_PACK)


@dataclass(frozen=True)
class DigestFinding:
    finding_id: str
    evidence_class: str
    topic: str
    statement: str
    #: Digest of the evidence the statement was derived from.
    fingerprint: str
    limitation: str
    model: str = ""
    factor: str = ""
    #: For a reader that words a finding itself (PHONE-AI-RESULTS): the sampler, scheduler, steps or CFG value it is
    #: about, and which way each measure went (``("kept" | "favourites" | "rated", 1 or -1)``).
    value: Any = None
    signals: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class Proposal:
    """Something the owner may accept later (LOOP-2). Building it changes nothing."""

    #: Stable for a kind, model and factor, so a decision about it can be remembered.
    proposal_id: str
    kind: str
    title: str
    reasons: tuple[str, ...]
    #: What accepting would do.
    changes: str
    #: Digest of what the card claims; it changes when the claim does, not on every new decision.
    fingerprint: str
    evidence_class: str
    limitation: str
    model: str = ""
    factor: str = ""
    #: Decisions on the model, for ranking by use.
    uses: int = 0
    #: The evidence count in plain words, as the card says it.
    evidence: str = ""
    #: Pictures the suggested test would make; ``None`` when that is not known yet.
    images: int | None = None
    #: ``test_this`` / ``prompt_note``: the options that differ. ``finish_or_close``: the experiment ids.
    targets: tuple[str, ...] = ()
    #: The next-action set's suggested experiment (AI-LEARN-830), when one fits.
    action_id: str = ""
    #: ``make_default``: the checkpoint name the controlled evidence was evaluated under, the model identity, the
    #: settings, and the profile to favourite (``None``: publish first).
    model_name: str = ""
    identity_key: str = ""
    settings: tuple[tuple[str, Any], ...] = ()
    profile: ProfileRef | None = None
    previous_favorite: ProfileRef | None = None
    finding_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Digest:
    findings: tuple[DigestFinding, ...] = ()
    proposals: tuple[Proposal, ...] = ()
    problems: tuple[str, ...] = ()

    @property
    def cards(self) -> tuple[Proposal, ...]:
        return self.proposals[:CARD_LIMIT]

    @property
    def more(self) -> tuple[Proposal, ...]:
        return self.proposals[CARD_LIMIT:]


@dataclass(frozen=True)
class ModelEvidence:
    """The controlled side of one model, as its existing authorities report it."""

    model_name: str
    publication: PublicationProposal | None = None
    favorite: ProfileRef | None = None
    actions: NextActionSet | None = None


@dataclass(frozen=True)
class ExperimentEntry:
    experiment_id: str
    name: str
    outcome: ExperimentOutcome
    #: Every variant's job has ended, so the experiment can be closed (``closure_blocker``).
    ended: bool
    #: What to add when unrated picture files are gone (``phone_open.pictures_note``).
    note: str = ""


@dataclass(frozen=True)
class DigestInputs:
    report: rates.Report
    matched: tuple[rates.MatchedModelRow, ...] = ()
    stage_picks: StagePickReport | None = None
    experiments: tuple[ExperimentEntry, ...] = ()
    #: ``checkpoint_key`` -> controlled evidence.
    models: Mapping[str, ModelEvidence] = field(default_factory=dict)
    problems: tuple[str, ...] = ()
    #: LOOP-4: the recorded outcomes of rated blind sittings. They give findings only.
    sitting_outcomes: tuple[SittingOutcome, ...] = ()
    #: CR-5: the owner's clip ratings, tallied. They give findings only.
    clip_reviews: clip_tallies.ClipReviewReport = field(
        default_factory=clip_tallies.ClipReviewReport
    )
    #: LEARN-PAIR P1c: what the owner kept by kind of picture. Findings only.
    clip_pairs: pair_tables.ClipPairReport | None = None


# -- helpers ------------------------------------------------------------------------------------------------------


def _finding(
    evidence_class: str,
    topic: str,
    statement: str,
    evidence: Any,
    limitation: str,
    *,
    model: str = "",
    factor: str = "",
    value: Any = None,
    signals: tuple[tuple[str, int], ...] = (),
) -> DigestFinding:
    return DigestFinding(
        "fnd-" + digest([evidence_class, topic, model, factor])[:16],
        evidence_class,
        topic,
        statement,
        digest(evidence)[:24],
        limitation,
        model,
        factor,
        value,
        signals,
    )


def proposal_id_for(kind: str, model: str = "", factor: str = "") -> str:
    """The stable id of a card of this kind, model and factor (the finish-or-close card has neither)."""

    return "prp-" + digest([kind, checkpoint_key(model), factor])[:16]


def is_open_work(entry: ExperimentEntry) -> bool:
    """Whether the finish-or-close card offers this experiment: its jobs ended, it is not closed, and its study
    is not an envelope one. The one rule ``_experiments`` and the phone's open-experiment list share."""

    outcome = entry.outcome
    if outcome.code == OUTCOME_AWAITING_EXECUTION:
        return False
    descriptor = study_catalog.lookup(outcome.study)
    study = descriptor.evidence_class if descriptor else study_catalog.CLASS_EXPLORATORY
    return entry.ended and not outcome.closed and study != study_catalog.CLASS_ENVELOPE


def _proposal(
    kind: str, claim: Any, *, model: str = "", factor: str = "", **fields: Any
) -> Proposal:
    return Proposal(
        proposal_id=proposal_id_for(kind, model, factor),
        kind=kind,
        fingerprint=digest(claim)[:24],
        model=model,
        factor=factor,
        **fields,
    )


def _counts(counts: rates.Counts) -> list[int]:
    return [counts.kept, counts.deleted, counts.favorites]


def _decisions_text(decided: int) -> str:
    return f"{decided} of your Keep and Delete decisions"


def _ratings_text(samples: Any, experiments: Any) -> str:
    if not samples or not experiments:
        return "saved controlled ratings"
    return f"{samples} controlled ratings in {experiments} experiment(s)"


def _share(counts: rates.Counts) -> str:
    return f"kept {rates.percent(counts.kept, counts.decided)} of {counts.decided}"


def _covered_settings(evidence: ModelEvidence | None) -> set[str]:
    """Settings of this model that already have a controlled finding, published or not."""

    publication = evidence.publication if evidence else None
    if publication is None:
        return set()
    covered = set(publication.settings)
    for profile in publication.prior_publications:
        covered.update(profile.settings)
    return covered


# -- observational ------------------------------------------------------------------------------------------------


def _suggested_action(evidence: ModelEvidence | None) -> NextAction | None:
    """The first ready, small enough experiment the next-action set already offers for the model."""

    actions = evidence.actions.actions if evidence and evidence.actions else ()
    for action in actions:
        images = action.workload_map().get("images_to_generate")
        if (
            action.kind in (ACTION_RUN_EXPERIMENT, ACTION_REPEAT_EXPERIMENT)
            and action.executable
            and images
            and images <= MAX_TEST_IMAGES
        ):
            return action
    return None


def _model_level(inputs: DigestInputs) -> tuple[list[DigestFinding], list[Proposal]]:
    findings: list[DigestFinding] = []
    proposals: list[Proposal] = []
    matched = {row.option: row for row in inputs.matched}
    for row in inputs.report.models:
        found = row.signals
        if not found:
            continue
        match = matched.get(row.option)
        if match is None or not rates.enough_to_compare(match.counts, match.rest):
            state = MATCH_UNTESTED
        elif set(found) & set(match.signals):
            state = MATCH_HOLDS
        else:
            state = MATCH_VANISHES
        statement = f"{row.option}: {_share(row.counts)}; against the other models {row.difference}. {state.capitalize()}"
        if match is not None:
            statement += (
                f" (same batch and pack row: {_share(match.counts)}, others {_share(match.rest)})"
            )
        finding = _finding(
            CLASS_OBSERVATIONAL,
            "model_keep_rate",
            statement + ".",
            [_counts(row.counts), _counts(match.counts), _counts(match.rest)]
            if match
            else [_counts(row.counts)],
            OBSERVED_LIMITATION,
            model=row.option,
            factor=rates.FACTOR_MODEL,
        )
        findings.append(finding)
        evidence = inputs.models.get(checkpoint_key(row.option))
        if state == MATCH_VANISHES or _covered_settings(evidence):
            continue
        action = _suggested_action(evidence)
        images = action.workload_map().get("images_to_generate") if action else None
        reasons = [statement + ".", "No controlled test of this model's recipe exists yet."]
        if action:
            reasons.append(action.purpose)
        proposals.append(
            _proposal(
                KIND_TEST_THIS,
                [sorted(found), state],
                model=row.option,
                factor=rates.FACTOR_MODEL,
                title=f"Test the recipe for {row.option}",
                reasons=tuple(reasons),
                changes=(
                    f"Prepares a test of at most {MAX_TEST_IMAGES} pictures; running it is a separate confirm. "
                    "No setting changes unless your ratings later earn a make-default card."
                ),
                evidence_class=CLASS_OBSERVATIONAL,
                limitation=OBSERVED_LIMITATION,
                uses=row.counts.decided,
                evidence=_decisions_text(row.counts.decided),
                images=images,
                action_id=action.action_id if action else "",
                finding_ids=(finding.finding_id,),
            )
        )
    return findings, proposals


def _factor_level(inputs: DigestInputs) -> tuple[list[DigestFinding], list[Proposal]]:
    findings: list[DigestFinding] = []
    proposals: list[Proposal] = []
    uses = {row.option: row.counts.decided for row in inputs.report.models}
    for model, factors in sorted(inputs.report.by_model.items()):
        for factor, rows in sorted(factors.items()):
            differing = []
            ids = []
            for row in rows:
                parts = [text for text in (row.difference, row.reasons) if text != rates.NOT_ENOUGH]
                if not parts:
                    continue
                finding = _finding(
                    CLASS_OBSERVATIONAL,
                    f"option:{row.option}",
                    f"{model}, {factor} {row.option}: {_share(row.counts)}; {'; '.join(parts)}.",
                    [
                        _counts(row.counts),
                        list(row.counts.delete_reasons),
                        row.difference,
                        row.reasons,
                    ],
                    OBSERVED_LIMITATION,
                    model=model,
                    factor=factor,
                    value=row.option if factor in _RECIPE_FACTORS else None,
                    signals=row.signals if factor in _RECIPE_FACTORS else (),
                )
                findings.append(finding)
                # A reason share alone is shown; only a keep or favourite difference makes a card.
                if row.difference != rates.NOT_ENOUGH:
                    differing.append((row, finding))
                    ids.append(finding.finding_id)
            if not differing:
                continue
            # Which options differ and which way; the running percentages are left out on purpose.
            claim = sorted([row.option, row.signals] for row, _ in differing)
            common: dict[str, Any] = {
                "reasons": tuple(finding.statement for _row, finding in differing),
                "evidence_class": CLASS_OBSERVATIONAL,
                "limitation": OBSERVED_LIMITATION,
                "uses": uses.get(model, 0),
                "evidence": _decisions_text(sum(row.counts.decided for row, _ in differing)),
                "targets": tuple(row.option for row, _ in differing),
                "finding_ids": tuple(ids),
            }
            if factor in _PROMPT_FACTORS or factor.startswith(rates.SLOT_PREFIX):
                proposals.append(
                    _proposal(
                        KIND_PROMPT_NOTE,
                        claim,
                        model=model,
                        factor=factor,
                        title=f"{factor} makes a difference on {model}",
                        changes="Records that you noted it. No PromptPack or setting changes.",
                        **common,
                    )
                )
                continue
            setting, variable = _RECIPE_FACTORS.get(factor, ("", ""))
            if not setting or setting in _covered_settings(
                inputs.models.get(checkpoint_key(model))
            ):
                continue
            proposals.append(
                _proposal(
                    KIND_TEST_THIS,
                    claim,
                    model=model,
                    factor=factor,
                    title=f"Test {variable} on {model}",
                    changes=(
                        f"Prepares a {variable} test of at most {MAX_TEST_IMAGES} pictures; running it is a "
                        "separate confirm. No setting changes unless your ratings later earn a make-default card."
                    ),
                    **common,
                )
            )
    return findings, proposals


def _stage_pick_findings(report: StagePickReport | None) -> list[DigestFinding]:
    if report is None:
        return []
    found = []
    for title, rows in (
        ("Stage path", report.by_stage_path),
        ("ADetailer profile", report.by_adetailer_profile),
    ):
        for row in rows:
            if row.difference == rates.NOT_ENOUGH:
                continue
            found.append(
                _finding(
                    CLASS_OBSERVATIONAL,
                    f"stage_pick:{title}:{row.option}",
                    f"{title} {row.option}: {row.difference} ({row.counts.earlier} of {row.counts.picks} picks).",
                    [row.counts.final, row.counts.earlier, row.counts.both, row.counts.neither],
                    STAGE_PICK_LIMITATION,
                    factor=title,
                )
            )
    return found


def _clip_findings(report: rates.Report) -> list[DigestFinding]:
    return [
        _finding(
            CLASS_VIDEO,
            f"clips:{row.engine}:{row.workflow}",
            f"Clips, {row.engine} / {row.workflow}: {_share(row.counts)}.",
            _counts(row.counts),
            VIDEO_LIMITATION,
        )
        for row in report.clips
    ]


def _clip_review_findings(
    report: rates.Report, reviews: clip_tallies.ClipReviewReport
) -> list[DigestFinding]:
    """CR-5: keep share and good-out-of-rated per category, per engine and workflow; Best of group by pair.

    Class ``video``; listed, never a proposal. Categories are kept apart and never combined into one score.
    """

    kept = {(row.engine, row.workflow): row.counts for row in report.clips}
    found = []
    for row in reviews.rows:
        counts = kept.get((row.engine, row.workflow))
        share = f"{_share(counts)}; " if counts is not None and counts.decided else ""
        found.append(
            _finding(
                CLASS_VIDEO,
                f"clip_review:{row.engine}:{row.workflow}",
                f"Clip ratings, {row.engine} / {row.workflow} ({row.clips} rated): {share}{row.text}.",
                [
                    row.clips,
                    _counts(counts) if counts is not None else [],
                    [(t.category, t.rated, t.good, t.partly) for t in row.categories],
                ],
                CLIP_REVIEW_LIMITATION,
            )
        )
    for pair in reviews.pairs:
        found.append(
            _finding(
                CLASS_VIDEO,
                f"clip_group:{pair.first}:{pair.second}",
                f"Best of group: {pair.text}",
                [pair.first, pair.second, pair.first_wins, pair.second_wins],
                CLIP_REVIEW_LIMITATION,
            )
        )
    return found


def _clip_pair_findings(report: pair_tables.ClipPairReport | None) -> list[DigestFinding]:
    """LEARN-PAIR P1c: kept-by-picture-kind cells that clear the CR-5 floors, and Best of group between recipes.

    Class ``video``; listed, never a proposal. Helper sets are left out (their names can be prompt-bearing); a cell
    below the floor is not a finding. One line says how many clips did not join.
    """

    if report is None or not report.clips:
        return []
    limitation = pair_tables.PAIR_LIMITATION
    found = [
        _finding(
            CLASS_VIDEO,
            "clip_pairs:coverage",
            f"Clip pairs: {report.joined} of {report.clips} clips joined to their picture; "
            f"{report.evidence_clips} used from {report.evidence_pictures} pictures.",
            [report.clips, report.joined, report.evidence_clips, report.evidence_pictures],
            limitation,
        )
    ]
    for block in report.kinds:
        for cell in block.cells:
            if cell.element == pair_tables.ELEMENT_HELPERS or not cell.shown:
                continue
            parts = [
                f"{cell.keep_text}" if cell.rated >= clip_tallies.MIN_RATED else "",
                f"{cell.motion_text}" if cell.motion_rated >= clip_tallies.MIN_RATED else "",
            ]
            found.append(
                _finding(
                    CLASS_VIDEO,
                    f"clip_pairs:{block.label}:{cell.element}:{cell.value}",
                    f"Clip pairs, {block.label}, {pair_tables.ELEMENTS[cell.element]} {cell.value}: "
                    + "; ".join(part for part in parts if part)
                    + ".",
                    [cell.tried, cell.rated, cell.kept, cell.motion_rated, cell.motion_good],
                    limitation,
                )
            )
    for pair in report.groups:
        if pair_tables.NO_HELPERS != pair.first[3] or pair_tables.NO_HELPERS != pair.second[3]:
            continue  # a helper's name can be prompt-bearing
        found.append(
            _finding(
                CLASS_VIDEO,
                f"clip_pair_group:{pair.first}:{pair.second}",
                f"Best of group, by recipe: {pair.text()}",
                [pair.first, pair.second, pair.first_wins, pair.second_wins],
                limitation,
            )
        )
    return found


def _sitting_findings(outcomes: Sequence[SittingOutcome]) -> list[DigestFinding]:
    """One finding per recorded sitting outcome (LOOP-4). Listed, never turned into a proposal."""

    found = []
    for row in outcomes:
        document = row.document
        title = str(document.get("title") or row.task_id)
        supports = f" Backs {row.supports}." if row.supports else ""
        found.append(
            _finding(
                CLASS_VIDEO if row.media == "video" else CLASS_BLIND_SITTING,
                f"sitting:{row.task_id}",
                f"Blind sitting {title}: {describe(document)}{supports}",
                row.fingerprint,
                SITTING_LIMITATION,
            )
        )
    return found


# -- controlled ---------------------------------------------------------------------------------------------------


def _favored(
    publication: PublicationProposal, favorite: ProfileRef | None
) -> GenerationProfile | None:
    """The published Learning revision the model's favorite points at, if it is one of these findings' lineages."""

    if favorite is None or favorite.kind != KIND_LEARNING:
        return None
    revisions = [p for p in publication.prior_publications if p.profile_id == favorite.profile_id]
    if favorite.revision is not None:
        revisions = [p for p in revisions if p.revision == favorite.revision]
    return max(revisions, key=lambda p: p.revision, default=None)


def _make_default(inputs: DigestInputs) -> tuple[list[DigestFinding], list[Proposal]]:
    findings: list[DigestFinding] = []
    proposals: list[Proposal] = []
    uses = {checkpoint_key(row.option): row.counts.decided for row in inputs.report.models}
    names = {checkpoint_key(row.option): row.option for row in inputs.report.models}
    for key, evidence in sorted(inputs.models.items()):
        publication = evidence.publication
        if publication is None:
            continue
        model = names.get(key) or evidence.model_name
        ids = []
        for item in publication.findings:
            finding = _finding(
                CLASS_CONTROLLED,
                f"recipe:{item.setting}",
                item.rationale,
                item.evidence_digest,
                CONTROLLED_LIMITATION,
                model=model,
                factor=item.setting,
                value=item.value if item.setting in _VALUE_SETTINGS else None,
                # The tested value with the highest mean rating (profile_publication).
                signals=(("rated", 1),) if item.setting in _VALUE_SETTINGS else (),
            )
            findings.append(finding)
            ids.append(finding.finding_id)

        current = _favored(publication, evidence.favorite)
        if publication.ready:
            settings = publication.settings
            profile = publication.already_published()
            claim: Any = [publication.evidence_digest, sorted(settings.items())]
            reasons = tuple(item.rationale for item in publication.findings)
            counted = _ratings_text(publication.sample_count, publication.experiment_count)
        else:
            # Not publishable now, but findings were published before: the latest of those revisions.
            profile = max(
                publication.prior_publications,
                key=lambda p: (p.created_at, p.revision, p.profile_id),
                default=None,
            )
            if profile is None:
                continue
            settings = dict(profile.settings)
            claim = [profile.profile_id, profile.revision]
            reasons = tuple(note.rationale for note in profile.evidence)
            counted = _ratings_text(
                profile.provenance.get("sample_count"),
                profile.provenance.get("experiment_count"),
            )
        if current is not None and dict(current.settings) == settings:
            continue  # the recipe already says this
        shown = ", ".join(f"{name}={value}" for name, value in sorted(settings.items()))
        first = (
            "Makes the published Learning profile"
            if profile
            else "Publishes a Learning profile and makes it"
        )
        proposals.append(
            _proposal(
                KIND_MAKE_DEFAULT,
                claim,
                model=model,
                factor="recipe",
                title=f"Use {shown} for {model}",
                reasons=reasons,
                changes=f"{first} the recipe for {model}. The current favourite is kept for Undo.",
                evidence_class=CLASS_CONTROLLED,
                limitation=CONTROLLED_LIMITATION,
                uses=uses.get(key, 0),
                evidence=counted,
                model_name=evidence.model_name,
                identity_key=publication.model.key,
                settings=tuple(sorted(settings.items())),
                profile=profile.ref if profile else None,
                previous_favorite=evidence.favorite,
                finding_ids=tuple(ids),
            )
        )
    return findings, proposals


# -- experiments --------------------------------------------------------------------------------------------------


def _experiments(inputs: DigestInputs) -> tuple[list[DigestFinding], list[Proposal]]:
    findings: list[DigestFinding] = []
    open_work: list[ExperimentEntry] = []
    for entry in inputs.experiments:
        outcome = entry.outcome
        if outcome.code == OUTCOME_AWAITING_EXECUTION:
            continue
        descriptor = study_catalog.lookup(outcome.study)
        study = descriptor.evidence_class if descriptor else study_catalog.CLASS_EXPLORATORY
        if study == study_catalog.CLASS_ENVELOPE:
            evidence_class, limitation = CLASS_ENVELOPE, ENVELOPE_LIMITATION
        elif study == study_catalog.CLASS_EXPLORATORY:
            evidence_class, limitation = CLASS_OBSERVATIONAL, EXPLORATORY_LIMITATION
        elif study == study_catalog.CLASS_LOCAL:
            evidence_class, limitation = CLASS_CONTROLLED, LOCAL_LIMITATION
        else:
            evidence_class, limitation = CLASS_CONTROLLED, CONTROLLED_LIMITATION
        findings.append(
            _finding(
                evidence_class,
                f"experiment:{entry.experiment_id}",
                f"{entry.name}: {outcome.text}.",
                [outcome.fingerprint, outcome.code, outcome.closed],
                limitation,
            )
        )
        if is_open_work(entry):
            open_work.append(entry)
    if not open_work:
        return findings, []
    # Unrated work first: finishing it needs no new generation.
    open_work.sort(
        key=lambda e: (e.outcome.code != OUTCOME_AWAITING_RATINGS, e.name.lower(), e.experiment_id)
    )
    awaiting = sum(e.outcome.code == OUTCOME_AWAITING_RATINGS for e in open_work)
    return findings, [
        _proposal(
            KIND_FINISH_OR_CLOSE,
            sorted([e.experiment_id, e.outcome.fingerprint] for e in open_work),
            title=f"Finish or close {len(open_work)} open experiment(s)",
            reasons=(
                f"{awaiting} await ratings; {len(open_work) - awaiting} finished and were left open.",
                *(f"{e.name}: {e.outcome.label}. {e.note}".rstrip() for e in open_work),
            ),
            changes=(
                "Opens Learning Review, or closes an experiment as it stands. Each close is confirmed; "
                "nothing is deleted."
            ),
            evidence_class=CLASS_CONTROLLED,
            limitation=FINISH_LIMITATION,
            evidence=f"{len(open_work)} open experiment(s)",
            images=0,
            targets=tuple(e.experiment_id for e in open_work),
        )
    ]


# -- the digest ---------------------------------------------------------------------------------------------------


def _rank(proposal: Proposal) -> tuple[Any, ...]:
    """Kind order, then the most-used model, then the cheapest known test."""

    return (
        KINDS.index(proposal.kind),
        -proposal.uses,
        proposal.images is None,
        proposal.images or 0,
        proposal.model.lower(),
        proposal.factor,
        proposal.proposal_id,
    )


def build_digest(inputs: DigestInputs) -> Digest:
    """Findings and ranked proposals from already-loaded inputs. Pure."""

    findings: list[DigestFinding] = []
    proposals: list[Proposal] = []
    for built in (
        _experiments(inputs),
        _make_default(inputs),
        _model_level(inputs),
        _factor_level(inputs),
    ):
        findings.extend(built[0])
        proposals.extend(built[1])
    findings.extend(_stage_pick_findings(inputs.stage_picks))
    findings.extend(_clip_findings(inputs.report))
    findings.extend(_clip_review_findings(inputs.report, inputs.clip_reviews))
    findings.extend(_clip_pair_findings(inputs.clip_pairs))
    findings.extend(_sitting_findings(inputs.sitting_outcomes))
    return Digest(tuple(findings), tuple(sorted(proposals, key=_rank)), inputs.problems)


# -- loading ------------------------------------------------------------------------------------------------------


def _load_experiments(
    root: Path | None, records_path: Path, problems: list[str]
) -> tuple[ExperimentEntry, ...]:
    # The store creates its folder, so it is only opened on one that already exists.
    if root is None or not Path(root).is_dir():
        return ()
    store = LearningExperimentStore(root)
    names: dict[str, str] = {}
    payloads: dict[str, Mapping[str, Any]] = {}
    unreadable = 0
    for handle in store.list_handles():
        payload = store.load_session(handle.experiment_id)
        if payload is None:
            unreadable += 1
            continue
        names[handle.experiment_id] = handle.display_name
        payloads[handle.experiment_id] = payload
    if unreadable:
        problems.append(f"{unreadable} saved experiment(s) could not be read.")
    # LEARNED-1: a plan still "queued" whose jobs are gone is read as History says, so it can be closed.
    from src.learning.experiment_abandon import default_lookup, reconcile_payload

    history = default_lookup()
    payloads = {key: reconcile_payload(saved, history) for key, saved in payloads.items()}
    outcomes = library_outcomes(payloads, records_path)
    ratings = ratings_by_experiment(records_path)
    entries: list[ExperimentEntry] = []
    for key, saved in payloads.items():
        entry = ExperimentEntry(key, names[key], outcomes[key], not closure_blocker(saved))
        if is_open_work(entry) and entry.outcome.code == OUTCOME_AWAITING_RATINGS:
            entry = replace(entry, note=_pictures_note(saved, ratings.get(key, {}), entry.outcome))
        entries.append(entry)
    return tuple(entries)


def _pictures_note(
    payload: Mapping[str, Any], ratings: Mapping[str, Any], outcome: ExperimentOutcome
) -> str:
    from src.learning import phone_open  # it imports this module

    unrated = int(outcome.unrated or 0)
    left = phone_open.pictures_left(payload, ratings) if unrated else 0
    return phone_open.pictures_note(unrated, left)


def _load_sitting_outcomes(records: Path, problems: list[str]) -> tuple[SittingOutcome, ...]:
    try:
        return read_outcomes(records)
    except OSError as exc:
        logger.warning("Sitting outcomes unavailable", exc_info=True)
        problems.append(f"Blind-sitting outcomes could not be read ({type(exc).__name__}).")
        return ()


def _load_clip_reviews(records: Path, problems: list[str]) -> clip_tallies.ClipReviewReport:
    try:
        return clip_tallies.load_clip_review_report(str(records))
    except OSError as exc:
        logger.warning("Clip ratings unavailable", exc_info=True)
        problems.append(f"Clip ratings could not be read ({type(exc).__name__}).")
        return clip_tallies.ClipReviewReport()


def _load_clip_pairs(
    load: Callable[[], pair_tables.ClipPairReport] | None, problems: list[str]
) -> pair_tables.ClipPairReport | None:
    if load is None:
        return None
    try:
        return load()
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        logger.warning("Clip pairs unavailable", exc_info=True)
        problems.append(f"Clip pairs could not be read ({type(exc).__name__}).")
        return None


def load_digest(
    records_path: str | os.PathLike[str],
    read_snapshots: Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]],
    *,
    experiments_root: Path | None = None,
    publication_service: ProfilePublicationService | None = None,
    next_actions_for: Callable[[str], NextActionSet | None] | None = None,
    catalogs: Mapping[str, Any] | None = None,
    snapshot_lookup: SnapshotLookup | None = None,
    labels: Mapping[str, str] | None = None,
    clip_pair_report: Callable[[], pair_tables.ClipPairReport] | None = None,
    read_facts: Callable[[Sequence[str]], Mapping[str, rates.JobFacts]] | None = None,
    read_profiles: Callable[[Sequence[str]], Mapping[str, str]] | None = None,
) -> Digest:
    """Read the existing sources and derive the digest. Blocking; call from a worker. Writes nothing.

    ``read_snapshots`` must be a read-only reader (``JobRepository.read_snapshots_for_jobs``). Without a publication
    service there is no controlled side, so nothing can be made a default; its profile store supplies the favorites.
    ``read_facts`` and ``read_profiles`` give what a caller already derived from a job's snapshot (``job_memo``).
    """

    records = Path(records_path)
    problems: list[str] = []
    decisions = rates.read_current_decisions(records)
    job_ids = sorted({d.job_id for d in decisions if d.job_id})
    if read_facts is not None:
        facts = read_facts(job_ids)
    else:
        facts = {job: rates.job_facts(snap) for job, snap in read_snapshots(job_ids).items()}
    report = rates.build_report(
        decisions, facts, labels=labels, reworks=rates.read_rework_results(records)
    )

    rating_log = read_rating_log(records, snapshot_lookup)
    problems.extend(rating_log.problems)
    names: dict[str, str] = {}
    for row in rating_log.rows:
        if name := str(row.get("primary_model") or ""):
            names.setdefault(checkpoint_key(name), name)
    for model_row in report.models:
        names.setdefault(checkpoint_key(model_row.option), model_row.option)

    models: dict[str, ModelEvidence] = {}
    controlled = {checkpoint_key(str(row.get("primary_model") or "")) for row in rating_log.rows}
    favorites = publication_service.store.favorites() if publication_service else {}
    for key, name in names.items():
        publication = favorite = actions = None
        try:
            if publication_service is not None and key in controlled:
                publication = publication_service.evaluate(
                    rating_log.rows, name, catalogs=catalogs, facts=rating_log.facts
                )
                favorite = favorites.get(publication.model.key)
            if next_actions_for is not None:
                with part("planner"):
                    actions = next_actions_for(name)
        except (KeyError, TypeError, ValueError, AttributeError, OSError) as exc:
            logger.warning("Controlled evidence unavailable for a model", exc_info=True)
            problems.append(
                f"{name}: controlled evidence could not be read ({type(exc).__name__})."
            )
        models[key] = ModelEvidence(name, publication, favorite, actions)

    with part("experiments"):
        experiments = _load_experiments(experiments_root, records, problems)
    with part("clip_pairs"):
        clip_pairs = _load_clip_pairs(clip_pair_report, problems)
    return build_digest(
        DigestInputs(
            report=report,
            matched=rates.matched_model_rows(decisions, facts),
            stage_picks=read_stage_picks(records, read_snapshots, read_profiles=read_profiles),
            experiments=experiments,
            models=models,
            sitting_outcomes=_load_sitting_outcomes(records, problems),
            clip_reviews=_load_clip_reviews(records, problems),
            clip_pairs=clip_pairs,
            problems=tuple(problems),
        )
    )
