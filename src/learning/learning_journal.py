"""LEARN-LOOP LOOP-2: the "What changed" journal - recipe changes and the keep rate since each one.

Design: ``docs/work_packages/LEARN-LOOP_closing_the_loop_design.md`` section 6.2. The journal is **derived** from the
``learning_proposal_decision`` rows, the profile revisions they name, the current Keep/Delete decisions (the LEARN-JOIN
rule) and the stored jobs. It is never stored, writes nothing and changes nothing.

The keep rate compares the model's decided images from jobs created before a change with those from jobs created after
it that used the new recipe (until the next change to that model). A job counts as using it when:

* **recorded** - a packs x models batch stored that profile in the job (``provenance.metadata.batch.cell.recipe``) and
  no PromptPack setting replaced part of it; no other job records which profile it used; or
* **matched** - the job records no profile, and every setting of the recipe equals the job's own.

Below ``MIN_IMAGES_PER_SIDE`` images on either side it says "not enough yet". It is an observation, not a test.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.generation_profiles.contract import (
    SETTING_KEYS,
    SETTING_VAE,
    GenerationProfile,
    ProfileRef,
)
from src.learning import decision_rates as rates
from src.learning.proposal_decisions import UNDONE, ProposalDecision, undoable
from src.utils.checkpoint_identity import checkpoint_key, checkpoint_stem

#: Where a favourite reaches (design 6.5-3, checked in LOOP-2): a phone pack run compiles from the Pipeline tab's
#: working settings and never reads a favourite.
SCOPE_TEXT = (
    "A recipe applies when this model is chosen in the Pipeline tab's model list and in packs x models batches "
    "with recipes on; a PromptPack's own saved settings still win. Phone pack runs do not read it: they use the "
    "Pipeline tab's current settings."
)
OBSERVED_TEXT = "Observed, not a controlled test: packs and days differ."
_GENERATION_STAGES = ("txt2img", "img2img")


@dataclass(frozen=True)
class JobRecipe:
    """The parts of one stored job the journal counts by."""

    model: str
    #: ISO UTC creation time, to the second.
    created: str
    #: Profile setting name -> the job's value (only those it states).
    settings: Mapping[str, Any]
    #: ``(kind, profile_id, revision)`` a packs x models batch recorded, else ``None``.
    recorded: tuple[str, str, int | None] | None = None
    #: A PromptPack setting replaced part of the recorded recipe.
    replaced: bool = False


@dataclass(frozen=True)
class KeepSince:
    before: rates.Counts
    since: rates.Counts
    #: Jobs after the change that count as using the recipe: by what they recorded, and by matching settings.
    recorded_jobs: int = 0
    matched_jobs: int = 0

    @property
    def enough(self) -> bool:
        return rates.enough_to_compare(self.before, self.since)

    @property
    def text(self) -> str:
        before, since = self.before.decided, self.since.decided
        if not self.enough:
            head = (
                f"Keep rate since: {rates.NOT_ENOUGH} ({since} decided images since, {before} before; "
                f"{rates.MIN_IMAGES_PER_SIDE} needed on each side)."
            )
        else:
            head = (
                f"Keep rate since: kept {rates.percent(self.since.kept, since)} of {since}; before, "
                f"{rates.percent(self.before.kept, before)} of {before}. {OBSERVED_TEXT}"
            )
        return (
            f"{head} Since: {self.recorded_jobs} job(s) recorded this recipe, {self.matched_jobs} matched by "
            "model, date and equal settings."
        )


@dataclass(frozen=True)
class JournalEntry:
    #: The accepted row's id (what Undo takes), also for the entry that reports its Undo.
    decision_id: str
    timestamp: str
    model: str
    headline: str
    because: str
    keep: KeepSince | None = None
    undoable: bool = False


def local_date(timestamp: str) -> str:
    try:
        return datetime.fromisoformat(timestamp).replace(tzinfo=UTC).astimezone().date().isoformat()
    except ValueError:
        return timestamp[:10]


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def job_recipe(snapshot: Mapping[str, Any], created: str) -> JobRecipe:
    """Read a stored NJR snapshot (the ``normalized_job`` envelope or the bare record)."""

    job = _mapping(snapshot.get("normalized_job")) or snapshot
    stages = job.get("stages")
    listed = [_mapping(stage) for stage in stages] if isinstance(stages, list) else []
    generating = [s for s in listed if s.get("stage_type") in _GENERATION_STAGES]
    stage = next((s for s in generating if s.get("enabled", True)), next(iter(generating), {}))
    config = _mapping(_mapping(job.get("workload")).get("config"))
    layers = (stage, _mapping(stage.get("extra")), _mapping(config.get("txt2img")), config)
    settings = {}
    for key in SETTING_KEYS:
        value = next((layer[key] for layer in layers if layer.get(key) not in (None, "")), None)
        if value is not None:
            settings[key] = value

    cell = _mapping(
        _mapping(_mapping(_mapping(job.get("provenance")).get("metadata")).get("batch")).get("cell")
    )
    ref = _mapping(_mapping(cell.get("recipe")).get("ref"))
    revision = ref.get("revision")
    recorded = (
        (
            str(ref["kind"]),
            str(ref["profile_id"]),
            revision if type(revision) is int else None,
        )
        if ref.get("kind") and ref.get("profile_id")
        else None
    )
    return JobRecipe(
        model=checkpoint_key(checkpoint_stem(stage.get("model") or config.get("model"))),
        created=str(created)[:19],
        settings=settings,
        recorded=recorded,
        replaced=bool(cell.get("recipe_replaced_by_pack")),
    )


def _same(left: Any, right: Any) -> bool:
    try:
        return float(left) == float(right)
    except (TypeError, ValueError):
        return str(left).strip().casefold() == str(right).strip().casefold()


def _uses(job: JobRecipe, profile: GenerationProfile) -> str:
    """``"recorded"``, ``"matched"`` or ``""``."""

    if job.recorded is not None:
        kind, profile_id, revision = job.recorded
        same = (kind, profile_id) == (profile.kind, profile.profile_id)
        return "recorded" if same and revision == profile.revision and not job.replaced else ""
    if not profile.settings:
        return ""
    for key, value in profile.settings.items():
        found = job.settings.get(key)
        if found is None and not (key == SETTING_VAE and not str(value).strip()):
            return ""
        if found is not None and not _same(found, value):
            return ""
    return "matched"


def _counts(decisions: Sequence[rates.Decision]) -> rates.Counts:
    kept = sum(d.disposition == "retain" for d in decisions)
    return rates.Counts(
        kept=kept,
        deleted=len(decisions) - kept,
        favorites=sum(d.favorite for d in decisions),
    )


def _keep_since(
    change: ProposalDecision,
    end: str,
    profile: GenerationProfile,
    images: Sequence[rates.Decision],
    jobs: Mapping[str, JobRecipe],
) -> KeepSince:
    model = checkpoint_key(change.model)
    before: list[rates.Decision] = []
    since: list[rates.Decision] = []
    how: dict[str, str] = {}
    for decision in images:
        job = jobs.get(decision.job_id)
        if job is None or decision.video or job.model != model or not job.created:
            continue
        if job.created < change.timestamp:
            before.append(decision)
        elif not end or job.created < end:
            if used := _uses(job, profile):
                since.append(decision)
                how[decision.job_id] = used
    return KeepSince(
        _counts(before),
        _counts(since),
        recorded_jobs=sum(value == "recorded" for value in how.values()),
        matched_jobs=sum(value == "matched" for value in how.values()),
    )


def _because(profile: GenerationProfile) -> str:
    ratings = profile.provenance.get("sample_count")
    experiments = profile.provenance.get("experiment_count")
    count = (
        f", {ratings} saved ratings in {experiments} experiment(s)"
        if ratings and experiments
        else ""
    )
    notes = " ".join(note.rationale for note in profile.evidence)
    return f"Because of a controlled finding{count}. {notes}".strip()


def _name(
    ref: ProfileRef | None, load_profile: Callable[[ProfileRef], GenerationProfile | None]
) -> str:
    if ref is None:
        return "no favourite"
    profile = load_profile(ref)
    return profile.name if profile else f"a {ref.kind} profile that can no longer be read"


def build_journal(
    decisions: Sequence[ProposalDecision],
    *,
    load_profile: Callable[[ProfileRef], GenerationProfile | None],
    images: Sequence[rates.Decision] = (),
    jobs: Mapping[str, JobRecipe] | None = None,
) -> tuple[JournalEntry, ...]:
    """Newest first. Pure over its inputs apart from ``load_profile``."""

    jobs = jobs or {}
    changes = [row for row in decisions if row.changes_favorite and row.profile is not None]
    can_undo = undoable(decisions)
    undone = {row.undoes for row in decisions if row.decision == UNDONE}
    entries = []
    for index, row in enumerate(changes):
        assert row.profile is not None
        date = local_date(row.timestamp)
        if row.decision == UNDONE:
            entries.append(
                JournalEntry(
                    row.undoes,
                    row.timestamp,
                    row.model,
                    f"On {date}, you undid a change: {row.model}'s favourite went back to "
                    f"{_name(row.previous_favorite, load_profile)}.",
                    "",
                )
            )
            continue
        profile = load_profile(row.profile)
        end = next(
            (
                later.timestamp
                for later in changes[index + 1 :]
                if later.identity_key == row.identity_key
            ),
            "",
        )
        name = profile.name if profile else "a Learning profile that can no longer be read"
        suffix = " (undone)" if row.decision_id in undone else ""
        entries.append(
            JournalEntry(
                row.decision_id,
                row.timestamp,
                row.model,
                f"On {date}, {row.model}'s recipe became {name}{suffix}.",
                _because(profile) if profile else "",
                _keep_since(row, end, profile, images, jobs) if profile else None,
                row.decision_id in can_undo,
            )
        )
    return tuple(reversed(entries))


def load_journal(
    decisions: Sequence[ProposalDecision],
    *,
    load_profile: Callable[[ProfileRef], GenerationProfile | None],
    read_images: Callable[[], Sequence[rates.Decision]],
    read_snapshots: Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]],
    read_created: Callable[[Sequence[str]], Mapping[str, str]],
    read_recipes: Callable[[Sequence[str]], Mapping[str, JobRecipe]] | None = None,
) -> tuple[JournalEntry, ...]:
    """Read only what a recorded change needs (nothing at all without one). Blocking; call from a worker."""

    if not any(row.changes_favorite for row in decisions):
        return ()
    images = read_images()
    ids = sorted({d.job_id for d in images if d.job_id})
    if read_recipes is not None:
        jobs = read_recipes(ids)
    else:
        created = read_created(ids)
        jobs = {
            job_id: job_recipe(snapshot, created.get(job_id, ""))
            for job_id, snapshot in read_snapshots(ids).items()
        }
    return build_journal(decisions, load_profile=load_profile, images=images, jobs=jobs)
