"""LEARN-PAIR P1a: what the pairs add up to, for the read-only report (counts and ids only, never prompt text).

Pure over ``ClipPair`` values and the owner's verdicts. Nothing here writes, proposes or averages: it answers "how many
clips join to a picture and its prompt, by which method, and how many of those have a verdict", the figures the owner
needs to decide whether Stage 2 is worth starting (design OD-P5). Constants and wording of the thresholds come from
CR-5 (``clip_review_tallies``): eight independent pictures is ``MIN_GROUPS``'s number.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from src.learning.clip_pairs import CLIP_KINDS, METHODS, UNJOINED_REASONS, ClipPair
from src.learning.clip_review_tallies import LIMITATION, MIN_GROUPS
from src.learning.decision_rates import read_current_decisions
from src.learning.framing_rules import RULES_VERSION, UNKNOWN
from src.review.clip_review import read_clip_reviews

#: Distinct pictures with a kept clip that a picture kind needs before Stage 2 could show a suggestion (OD-P5).
GATE_KEPT_PICTURES = MIN_GROUPS
_EXAMPLES = 5


@dataclass(frozen=True)
class ClipVerdicts:
    """The owner's current verdicts on clips, by clip job id (from the evidence file, read-only)."""

    kept: frozenset[str] = frozenset()
    deleted: frozenset[str] = frozenset()
    #: A CR-2 rating row exists (any categories set) / Best of group was chosen.
    rated: frozenset[str] = frozenset()
    best: frozenset[str] = frozenset()
    #: Clip decisions that name no job (cannot be paired by id), and all clip decisions read.
    unnamed_decisions: int = 0
    decisions: int = 0

    def any(self, job_id: str) -> bool:
        return job_id in self.kept or job_id in self.deleted or job_id in self.rated


def read_verdicts(records_path: str | Path) -> ClipVerdicts:
    """Keep and Delete decisions on clips and CR-2 ratings, from the evidence file (a missing file means none)."""

    kept: set[str] = set()
    deleted: set[str] = set()
    unnamed = decisions = 0
    for decision in read_current_decisions(records_path):
        if not decision.video:
            continue
        decisions += 1
        if not decision.job_id:
            unnamed += 1
        elif decision.disposition == "retain":
            kept.add(decision.job_id)
        else:
            deleted.add(decision.job_id)
    rated: set[str] = set()
    best: set[str] = set()
    for (job_id, _digest), rating in read_clip_reviews(records_path).items():
        if not job_id:
            continue
        if rating.categories:
            rated.add(job_id)
        if rating.best is True:
            best.add(job_id)
    return ClipVerdicts(
        frozenset(kept), frozenset(deleted), frozenset(rated), frozenset(best), unnamed, decisions
    )


@dataclass(frozen=True)
class Coverage:
    """How many of a set of clips have a verdict, by kind of verdict (a clip may have several)."""

    clips: int = 0
    with_verdict: int = 0
    kept: int = 0
    deleted: int = 0
    rated: int = 0
    best_of_group: int = 0


def coverage(pairs: Iterable[ClipPair], verdicts: ClipVerdicts) -> Coverage:
    found = [pair.clip_job_id for pair in pairs]
    return Coverage(
        clips=len(found),
        with_verdict=sum(verdicts.any(job) for job in found),
        kept=sum(job in verdicts.kept for job in found),
        deleted=sum(job in verdicts.deleted for job in found),
        rated=sum(job in verdicts.rated for job in found),
        best_of_group=sum(job in verdicts.best for job in found),
    )


@dataclass(frozen=True)
class WorkflowRow:
    workflow: str
    clips: int
    by_method: Mapping[str, int]
    unjoined: int
    verified: int
    kept: int


@dataclass(frozen=True)
class KindRow:
    """One picture kind among the evidence clips: how many clips, distinct pictures and pictures with a kept clip."""

    label: str
    clips: int
    pictures: int
    kept_pictures: int

    @property
    def clears_gate(self) -> bool:
        return self.kept_pictures >= GATE_KEPT_PICTURES


@dataclass(frozen=True)
class PairSummary:
    clips: int
    kinds: Mapping[str, int]
    by_method: Mapping[str, int]
    joined: int
    verified: int
    unverified_path: int
    reasons: Mapping[str, int]
    examples: Mapping[str, tuple[str, ...]]
    hops: Mapping[int, int]
    origins: Mapping[str, int]
    reworked: int
    no_motion_record: int
    workflows: tuple[WorkflowRow, ...]
    all_clips: Coverage
    joined_clips: Coverage
    evidence_clips: Coverage
    evidence_pictures: int
    kept_pictures: int
    kind_rows: tuple[KindRow, ...]
    unknown_framing: int
    verdicts: ClipVerdicts = field(default_factory=ClipVerdicts)


def summarize(pairs: Sequence[ClipPair], verdicts: ClipVerdicts) -> PairSummary:
    joined = [pair for pair in pairs if pair.joined]
    evidence = [pair for pair in joined if pair.teaches]
    unjoined = [pair for pair in pairs if not pair.joined]
    examples: dict[str, list[str]] = defaultdict(list)
    for pair in unjoined:
        if len(examples[pair.reason]) < _EXAMPLES:
            examples[pair.reason].append(pair.clip_job_id)

    rows: list[WorkflowRow] = []
    for workflow in sorted({pair.workflow_id or "(none)" for pair in pairs}):
        of = [pair for pair in pairs if (pair.workflow_id or "(none)") == workflow]
        rows.append(
            WorkflowRow(
                workflow,
                len(of),
                {method: sum(pair.method == method for pair in of) for method in METHODS},
                sum(not pair.joined for pair in of),
                sum(pair.joined and pair.verified for pair in of),
                sum(pair.clip_job_id in verdicts.kept for pair in of),
            )
        )

    pictures: dict[str, set[str]] = defaultdict(set)
    kept_pictures: dict[str, set[str]] = defaultdict(set)
    clips_of: Counter[str] = Counter()
    for pair in evidence:
        if pair.picture is None or not pair.picture_key:
            continue
        label = pair.picture.label
        clips_of[label] += 1
        pictures[label].add(pair.picture_key)
        if pair.clip_job_id in verdicts.kept:
            kept_pictures[label].add(pair.picture_key)
    kind_rows = tuple(
        sorted(
            (
                KindRow(label, clips_of[label], len(pictures[label]), len(kept_pictures[label]))
                for label in clips_of
            ),
            key=lambda row: (-row.kept_pictures, -row.pictures, row.label),
        )
    )
    return PairSummary(
        clips=len(pairs),
        kinds={kind: sum(pair.kind == kind for pair in pairs) for kind in CLIP_KINDS},
        by_method={method: sum(pair.method == method for pair in joined) for method in METHODS},
        joined=len(joined),
        verified=sum(pair.verified for pair in joined),
        unverified_path=sum(not pair.verified for pair in joined),
        reasons={
            reason: sum(pair.reason == reason for pair in unjoined) for reason in UNJOINED_REASONS
        },
        examples={reason: tuple(found) for reason, found in sorted(examples.items())},
        hops=dict(sorted(Counter(pair.hops for pair in joined).items())),
        origins=dict(sorted(Counter(pair.origin for pair in joined).items())),
        reworked=sum(pair.hops > 1 for pair in joined),
        no_motion_record=sum(not pair.has_motion_record for pair in pairs),
        workflows=tuple(rows),
        all_clips=coverage(pairs, verdicts),
        joined_clips=coverage(joined, verdicts),
        evidence_clips=coverage(evidence, verdicts),
        evidence_pictures=len({pair.picture_key for pair in evidence if pair.picture_key}),
        kept_pictures=len(
            {
                pair.picture_key
                for pair in evidence
                if pair.picture_key and pair.clip_job_id in verdicts.kept
            }
        ),
        kind_rows=kind_rows,
        unknown_framing=sum(
            pair.picture is not None and pair.picture.framing == UNKNOWN for pair in evidence
        ),
        verdicts=verdicts,
    )


# -- the text of the report ------------------------------------------------------------------------------------------


def _share(part: int, whole: int) -> str:
    return f"{part} ({100 * part / whole:.0f}%)" if whole else f"{part} (-)"


def _coverage_line(name: str, found: Coverage) -> str:
    return (
        f"  {name}: {found.clips} clips; with any verdict {_share(found.with_verdict, found.clips)}; "
        f"kept {found.kept}, deleted {found.deleted}, CR-2 rated {found.rated}, best of group {found.best_of_group}"
    )


def render_report(summary: PairSummary, *, header: Sequence[str] = ()) -> str:
    """The report as text. Closed values, counts and job ids only: nothing here can carry a prompt."""

    total = summary.clips
    lines = [*header, "LEARN-PAIR P1a report: clip to picture join (read-only)", ""]
    lines += [
        f"Clips read (completed video jobs): {total}",
        "By how the clip was made: "
        + ", ".join(f"{kind} {count}" for kind, count in summary.kinds.items() if count),
        "",
        "Join (a clip reaches its picture and the job that holds the txt2img prompt)",
        f"  joined {_share(summary.joined, total)}; unjoined {_share(total - summary.joined, total)}",
        "  by method: "
        + ", ".join(f"{method} {summary.by_method.get(method, 0)}" for method in METHODS),
        f"  verified {summary.verified}, path-only (unverified) {summary.unverified_path}",
        "  hops from the clip: "
        + (", ".join(f"{hops}: {count}" for hops, count in summary.hops.items()) or "none")
        + f"; reached through a re-work chain {summary.reworked}",
        "  prompt found at: "
        + (", ".join(f"{origin} {count}" for origin, count in summary.origins.items()) or "none"),
        "",
        "Unjoined, by reason",
    ]
    for reason, count in summary.reasons.items():
        if count:
            sample = ", ".join(summary.examples.get(reason, ()))
            lines.append(f"  {reason}: {count}" + (f"  (e.g. {sample})" if sample else ""))
    if not any(summary.reasons.values()):
        lines.append("  none")
    lines += ["", "By workflow: clips | lineage batch hash path | unjoined | verified | kept"]
    for flow in summary.workflows:
        methods = " ".join(str(flow.by_method.get(method, 0)) for method in METHODS)
        lines.append(
            f"  {flow.workflow}: {flow.clips} | {methods} | {flow.unjoined} | {flow.verified} | {flow.kept}"
        )
    verdicts = summary.verdicts
    lines += [
        "",
        "Verdict coverage (Keep or Delete on the clip's job, CR-2 rating rows)",
        _coverage_line("all clips", summary.all_clips),
        _coverage_line("joined clips", summary.joined_clips),
        _coverage_line("evidence clips (verified, one still picture)", summary.evidence_clips),
        f"  clip decisions read {verdicts.decisions}; naming no job (cannot be paired) {verdicts.unnamed_decisions}",
        f"  clips with no motion record (made before V1): {summary.no_motion_record}",
        "",
        f"Evidence pictures: {summary.evidence_pictures} distinct; with a kept clip: {summary.kept_pictures}",
        f"Picture kinds (framing rules v{RULES_VERSION}: framing / subjects / orientation); "
        f"gate: {GATE_KEPT_PICTURES} pictures with a kept clip",
        f"  clips whose framing is unknown: {_share(summary.unknown_framing, summary.evidence_clips.clips)}",
    ]
    for row in summary.kind_rows:
        mark = "clears" if row.clears_gate else "below"
        lines.append(
            f"  {row.label}: {row.clips} clips, {row.pictures} pictures, "
            f"{row.kept_pictures} with a kept clip ({mark} the gate)"
        )
    lines += [
        "  kinds clearing the gate: " + str(sum(row.clears_gate for row in summary.kind_rows)),
        "",
        f"Limitation: {LIMITATION}. Counts of the owner's own choices, not a comparison. No prompt text is in this report.",
    ]
    return "\n".join(lines) + "\n"


__all__ = [
    "GATE_KEPT_PICTURES",
    "ClipVerdicts",
    "Coverage",
    "KindRow",
    "PairSummary",
    "WorkflowRow",
    "coverage",
    "read_verdicts",
    "render_report",
    "summarize",
]
