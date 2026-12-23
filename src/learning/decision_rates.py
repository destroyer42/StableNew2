"""LEARN-JOIN: what the owner keeps. Keep and favourite rates from review decisions, joined to each job's NJR.

Read-only and observational. A unit is one image (the SHA-256 of its bytes); its current decision is the last desktop
or phone disposition row for those bytes. Each decision is joined by job id to the job's immutable NJR snapshot, and
counted under the model that generated it and, within that model, under the slot values, LoRAs, embeddings, sampler,
steps, CFG, PromptPack and batch it was made with.

REVIEW-LANES stage pairs (design section 7): a job's stage versions of one picture decided together (their rows carry
``review_pair``) are **one** unit. It is kept when any member is kept (Keep final, Keep this, Keep both) and deleted
only when every member is (Neither). A version set aside for another (``superseded``) is not a dislike: it is never
counted as a Delete. Rows written before stage pairs, where the owner decided each stage image on its own, are left as
they are (``src/learning/stage_picks.py`` reports how many such jobs there are).

Nothing here writes anything, and nothing here feeds ``RecommendationEngine``, publication, Apply or any setting
(Learning invariant 5: observational evidence is manual-only). The data is not controlled: packs, models and days are
mixed, so a difference describes what was kept, not why. One reader may turn a difference into a **proposal** (owner
decision OD-L1, 2026-11-30): ``src/learning/learning_digest.py``, and only as "test this" or "prompt note", never a
default. :func:`matched_model_rows` gives it the models compared within the same batch and PromptPack row. The LOOP-2
journal (``learning_journal``) also counts these decisions before and after an accepted recipe change, as a report.

REVIEW-LANES (LANES-F) adds, from the same rows: the share of deletes that named each reason, the share of keeps that
named each positive, and the share of keeps that went to the Rework lane ("needed fixing"; a Keep into Rework still
counts as a keep). Each is compared with the rest of its group by the same rule as the keep rate. Reasons are read from
``review_reasons``, else from an older phone's ``review_tags``. Clips get a count table of reasons by engine and
workflow, with no significance rule.

This module is Tk-free and does no I/O of its own beyond :func:`read_current_decisions`.
"""

from __future__ import annotations

import json
import math
import os
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from statistics import NormalDist
from typing import Any

from src.learning.learning_record import (
    JOB_LINK_KIND,
    REVIEW_PAIR_KEY,
    REWORK_RESULT_KIND,
    is_set_aside,
)
from src.review.review_lists import NEEDS_FIX_TAG, REWORK_LANE, TAG_REASONS
from src.utils.checkpoint_identity import checkpoint_key, checkpoint_stem

DISPOSITION_RECORD_KIND = "review_disposition"
#: The decisions that count; ``rework`` and ``cleared`` say nothing about keeping.
COUNTED = ("retain", "discard")
#: Both sides of a comparison need at least this many images before the interval is looked at.
MIN_IMAGES_PER_SIDE = 30
CONFIDENCE = 0.95
NOT_ENOUGH = "not enough yet"
UNKNOWN_MODEL = "(unknown model)"
UNKNOWN_ENGINE = "(job not found)"
_VIDEO_SUFFIXES = (".mp4", ".webm", ".mov", ".gif")
_GENERATION_STAGES = ("txt2img", "img2img")
_VIDEO_STAGES = ("video_workflow", "svd_native", "animatediff")
_REASON_ID = re.compile(r"[a-z][a-z0-9_]{1,31}")

FACTOR_MODEL = "Model"
FACTOR_BATCH = "Batch"
FACTOR_LORA = "LoRA"
FACTOR_EMBEDDING = "Embedding"
#: Between the two names of a Sampler option that recorded both.
SAMPLER_SCHEDULER_SEPARATOR = " / "
FACTOR_SAMPLER = "Sampler"
FACTOR_STEPS = "Steps"
FACTOR_CFG = "CFG"
FACTOR_PACK = "PromptPack"
SLOT_PREFIX = "Slot: "


@dataclass(frozen=True)
class Decision:
    """The current Keep or Delete of one image."""

    digest: str
    disposition: str
    favorite: bool = False
    tags: tuple[str, ...] = ()
    job_id: str = ""
    model: str = ""
    video: bool = False
    batch: Mapping[str, Any] | None = None
    #: REVIEW-LANES: the reason ids (a delete's reasons or a keep's positives) and a keep's lane.
    reasons: tuple[str, ...] = ()
    lane: str = ""
    #: REVIEW-LANES: the other images this unit covers (a stage pair's members, decided together).
    members: tuple[str, ...] = ()
    #: When the decision row was written, as stored ("" when the row has no time).
    decided_at: str = ""


@dataclass(frozen=True)
class JobFacts:
    """The parts of one job's NJR a decision is counted under (no prompt text is kept)."""

    model: str = ""
    model_name: str = ""
    #: factor -> the options this job used (one for most factors; several LoRAs or embeddings).
    factors: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    batch_id: str = ""
    batch_name: str = ""
    #: A clip's video engine and workflow (empty for a picture).
    engine: str = ""
    workflow: str = ""
    #: LOOP-1: the PromptPack and row the job was compiled from (empty when it has none).
    pack_row: str = ""


@dataclass(frozen=True)
class Counts:
    kept: int = 0
    deleted: int = 0
    favorites: int = 0
    tags: tuple[tuple[str, int], ...] = ()
    #: Deletes that named at least one reason, and how often each reason was named.
    reasoned_deletes: int = 0
    delete_reasons: tuple[tuple[str, int], ...] = ()
    #: Keeps that named at least one positive, and how often each was named.
    reasoned_keeps: int = 0
    keep_reasons: tuple[tuple[str, int], ...] = ()
    #: Keeps that went to the Rework lane.
    needed_fixing: int = 0

    @property
    def decided(self) -> int:
        return self.kept + self.deleted


#: The rates that differ and which way: ``(("kept", -1), ("favourites", 1))``.
Signals = tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class OptionRow:
    option: str
    counts: Counts
    #: What the comparison with the rest of the group shows, or ``NOT_ENOUGH``.
    difference: str = NOT_ENOUGH
    #: REVIEW-LANES: the reason, positive and needed-fixing shares that differ from the rest, or ``NOT_ENOUGH``.
    reasons: str = NOT_ENOUGH
    #: LOOP-1: ``difference`` as data (empty when it is ``NOT_ENOUGH``).
    signals: Signals = ()


@dataclass(frozen=True)
class ClipRow:
    """One engine and workflow of the clip count table (no significance rule: clips are few)."""

    engine: str
    workflow: str
    counts: Counts


@dataclass(frozen=True)
class ReworkCounts:
    """DATA-HOLES: finished re-works and what the owner decided about their results."""

    #: Source pictures with at least one recorded result, and those of them that had a decision when re-worked.
    sources: int = 0
    decided_sources: int = 0
    #: Re-work jobs that finished, and those that failed or were cancelled.
    jobs: int = 0
    failed: int = 0
    #: Result images by their current decision.
    kept: int = 0
    deleted: int = 0
    undecided: int = 0


@dataclass(frozen=True)
class Report:
    overall: Counts
    #: Current image decisions that found no job (no job id, or the job is not in the repository).
    unjoined: int
    #: Current Keep / Delete decisions on videos, which this report does not cover.
    videos: int
    #: Published images still without a decision; ``None`` when the publish ledger could not be read.
    undecided: int | None
    models: tuple[OptionRow, ...]
    #: model name -> factor -> rows.
    by_model: Mapping[str, Mapping[str, tuple[OptionRow, ...]]]
    batches: tuple[OptionRow, ...]
    #: Current clip decisions by engine and workflow, most decided first.
    clips: tuple[ClipRow, ...] = ()
    #: Reason id -> label, for showing (``reason_labels``); an id without one is shown as it is.
    labels: Mapping[str, str] = field(default_factory=dict)
    reworks: ReworkCounts = field(default_factory=ReworkCounts)
    #: CR-5: the clip ratings tallied (``clip_review_tallies``); ``None`` when none were read.
    clip_reviews: Any = None
    #: PHONE-AI-RESULTS: ready lines on jobs made from an AI suggestion (``suggestion_outcomes``).
    suggestions: tuple[str, ...] = ()

    @property
    def joined(self) -> int:
        return self.overall.decided - self.unjoined


# -- decisions ----------------------------------------------------------------------------------------------------


def current_decisions(rows: Iterable[Mapping[str, Any]]) -> list[Decision]:
    """The current Keep / Delete per image from evidence rows in append order.

    The last row for the bytes wins (Undo and Re-work remove the image from the count). A job id or batch stamp
    recorded by an earlier row for the same bytes is kept when the latest row lacks it. A ``review_job_link`` row
    (DATA-HOLES backfill) names the job only when no decision row does.
    """

    latest: dict[str, Mapping[str, Any]] = {}
    job_ids: dict[str, str] = {}
    batches: dict[str, Mapping[str, Any]] = {}
    models: dict[str, str] = {}
    linked: dict[str, str] = {}
    for row in rows:
        metadata = row.get("metadata") if isinstance(row, Mapping) else None
        if not isinstance(metadata, Mapping):
            continue
        if metadata.get("record_kind") == JOB_LINK_KIND:
            digest = str(metadata.get("artifact_sha256") or "").strip().lower()
            if digest and (job_id := str(metadata.get("source_job_id") or "").strip()):
                linked[digest] = job_id
            continue
        if metadata.get("record_kind") != DISPOSITION_RECORD_KIND:
            continue
        digest = str(metadata.get("artifact_sha256") or "").strip().lower()
        if not digest:
            continue
        latest[digest] = row
        if job_id := str(metadata.get("source_job_id") or "").strip():
            job_ids[digest] = job_id
        if isinstance(batch := metadata.get("review_batch"), Mapping):
            batches[digest] = batch
        if model := str(row.get("primary_model") or "").strip():
            models[digest] = model
    found: list[Decision] = []
    #: REVIEW-LANES: stage pair group -> ``(order, decision)`` of its members decided together.
    paired: dict[str, list[tuple[int, Decision]]] = {}
    set_aside: dict[str, list[str]] = {}
    for digest, row in latest.items():
        metadata = row["metadata"]
        disposition = str(metadata.get("review_disposition") or "")
        if disposition not in COUNTED:
            continue
        pair = _mapping(metadata.get(REVIEW_PAIR_KEY))
        group = str(pair.get("group") or "")
        if is_set_aside(metadata):
            set_aside.setdefault(group, []).append(digest)
            continue
        tags = metadata.get("review_tags")
        image_path = str(metadata.get("image_path") or "").lower()
        decision = Decision(
            digest=digest,
            disposition=disposition,
            favorite=disposition == "retain" and metadata.get("review_favorite") is True,
            tags=tuple(str(tag) for tag in tags) if isinstance(tags, list) else (),
            job_id=job_ids.get(digest) or linked.get(digest, ""),
            model=models.get(digest, ""),
            video=image_path.endswith(_VIDEO_SUFFIXES),
            batch=batches.get(digest),
            reasons=decision_reasons(metadata),
            lane=decision_lane(metadata) if disposition == "retain" else "",
            decided_at=str(row.get("timestamp") or ""),
        )
        if group:
            order = pair.get("order")
            paired.setdefault(group, []).append((order if type(order) is int else 0, decision))
        else:
            found.append(decision)
    for group, members in paired.items():
        found.append(_stage_unit(members, set_aside.get(group, [])))
    return found


def _stage_unit(members: list[tuple[int, Decision]], set_aside: list[str]) -> Decision:
    """One unit for a stage pair: kept when any member is kept, else deleted. It is named by its latest-stage member
    (the kept one with the latest stage when any is kept) and covers the rest, set-aside versions included."""

    ordered = [decision for _order, decision in sorted(members, key=lambda found: found[0])]
    kept = [decision for decision in ordered if decision.disposition == "retain"]
    chosen = (kept or ordered)[-1]
    tags = tuple(dict.fromkeys(tag for decision in ordered for tag in decision.tags))
    reasons = tuple(dict.fromkeys(reason for decision in ordered for reason in decision.reasons))
    covered = tuple(decision.digest for decision in ordered if decision is not chosen)
    return Decision(
        digest=chosen.digest,
        disposition="retain" if kept else "discard",
        favorite=any(decision.favorite for decision in kept),
        tags=tags,
        job_id=chosen.job_id or next((d.job_id for d in ordered if d.job_id), ""),
        model=chosen.model,
        video=chosen.video,
        batch=chosen.batch,
        reasons=reasons,
        lane=chosen.lane if kept else "",
        members=(*covered, *set_aside),
        decided_at=max(decision.decided_at for decision in ordered),
    )


def decision_reasons(metadata: Mapping[str, Any]) -> tuple[str, ...]:
    """The row's reason ids; an older phone's row has only its tags (REVIEW-LANES 4.2 mapping)."""

    found = metadata.get("review_reasons")
    if not isinstance(found, list):
        tags = metadata.get("review_tags")
        found = [TAG_REASONS.get(str(tag), "") for tag in tags] if isinstance(tags, list) else []
    return tuple(dict.fromkeys(str(entry) for entry in found if _REASON_ID.fullmatch(str(entry))))


def decision_lane(metadata: Mapping[str, Any]) -> str:
    """A keep's lane id; an older phone's ``needs_fix`` tag meant Rework."""

    lane = metadata.get("review_lane")
    if isinstance(lane, Mapping) and _REASON_ID.fullmatch(str(lane.get("id") or "")):
        return str(lane["id"])
    tags = metadata.get("review_tags")
    return REWORK_LANE if isinstance(tags, list) and NEEDS_FIX_TAG in tags else ""


def read_current_decisions(records_path: str | os.PathLike[str]) -> list[Decision]:
    """Read the evidence file (read-only; unparseable lines are skipped; a missing file means no decisions)."""

    def rows() -> Iterable[Mapping[str, Any]]:
        path = Path(records_path)
        if not path.is_file():
            return
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if DISPOSITION_RECORD_KIND not in line and JOB_LINK_KIND not in line:
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, Mapping):
                    yield row

    return current_decisions(rows())


def read_rework_results(records_path: str | os.PathLike[str]) -> list[Mapping[str, Any]]:
    """The ``review_rework_result`` rows' metadata, one per re-work job (the last row for a job wins)."""

    path = Path(records_path)
    found: dict[str, Mapping[str, Any]] = {}
    if not path.is_file():
        return []
    with open(path, encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if REWORK_RESULT_KIND not in line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            metadata = _mapping(_mapping(row).get("metadata"))
            if metadata.get("record_kind") == REWORK_RESULT_KIND:
                found[str(metadata.get("rework_job_id") or "")] = metadata
    return list(found.values())


def rework_counts(
    results: Iterable[Mapping[str, Any]], decisions: Sequence[Decision]
) -> ReworkCounts:
    """Re-work jobs and the current Keep / Delete of their result images (joined by the bytes)."""

    current: dict[str, str] = {}
    for decision in decisions:
        for digest in (decision.digest, *decision.members):
            current[digest] = decision.disposition
    sources: set[str] = set()
    decided: set[str] = set()
    outputs: dict[str, str] = {}
    jobs = failed = 0
    for result in results:
        digest = str(result.get("artifact_sha256") or "")
        sources.add(digest)
        # LANE-FREE: a source that was only held in a lane had not been decided.
        if _mapping(result.get("source_decision")).get("disposition") not in (None, "", "hold"):
            decided.add(digest)
        jobs += 1
        failed += int(result.get("rework_status") != "completed")
        listed = result.get("outputs")
        for output in listed if isinstance(listed, list) else ():
            if made := str(_mapping(output).get("artifact_sha256") or "").lower():
                outputs[made] = current.get(made, "")
    return ReworkCounts(
        sources=len(sources),
        decided_sources=len(decided),
        jobs=jobs,
        failed=failed,
        kept=sum(value == "retain" for value in outputs.values()),
        deleted=sum(value == "discard" for value in outputs.values()),
        undecided=sum(value == "" for value in outputs.values()),
    )


# -- job facts ----------------------------------------------------------------------------------------------------


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _number(value: Any) -> str:
    if isinstance(value, bool) or value in (None, ""):
        return ""
    try:
        return f"{float(value):g}"
    except (TypeError, ValueError):
        return ""


def _embedding_weight(name: str, prompt: str) -> str:
    """The authored attention weight of ``name`` in a prompt: ``(name:1.2)`` or the tag form; else 1."""

    pattern = rf"\(\s*(?:<embedding:)?{re.escape(name)}>?\s*:\s*([+-]?\d+(?:\.\d+)?)\s*\)"
    match = re.search(pattern, prompt, re.IGNORECASE)
    return _number(match.group(1)) if match else "1"


def _generation_stage(stages: Any) -> Mapping[str, Any]:
    listed = [_mapping(stage) for stage in stages] if isinstance(stages, list) else []
    generating = [stage for stage in listed if stage.get("stage_type") in _GENERATION_STAGES]
    for stage in generating:
        if stage.get("enabled", True):
            return stage
    return generating[0] if generating else {}


def job_facts(snapshot: Mapping[str, Any]) -> JobFacts:
    """The recipe of a stored NJR snapshot (the ``normalized_job`` envelope or the bare record)."""

    job = _mapping(snapshot.get("normalized_job")) or snapshot
    stage = _generation_stage(job.get("stages"))
    workload = _mapping(job.get("workload"))
    config = _mapping(workload.get("config"))
    provenance = _mapping(job.get("provenance"))
    source = _mapping(job.get("source"))

    model_name = checkpoint_stem(stage.get("model") or config.get("model"))
    factors: dict[str, tuple[str, ...]] = {}

    def add(factor: str, *options: str) -> None:
        if chosen := tuple(dict.fromkeys(option for option in options if option)):
            factors[factor] = chosen

    slots = _mapping(provenance.get("matrix_slot_values"))
    for slot, value in slots.items():
        add(f"{SLOT_PREFIX}{slot}", " ".join(str(value).split()))

    loras = provenance.get("lora_tags")
    add(
        FACTOR_LORA,
        *(
            f"{tag.get('name')} @ {_number(tag.get('weight')) or '1'}"
            for tag in (map(_mapping, loras) if isinstance(loras, list) else ())
            if tag.get("name")
        ),
    )

    prompt_info = _mapping(provenance.get("txt2img_prompt_info"))
    embeddings: list[str] = []
    for key, prompt_key, label in (
        ("positive_embeddings", "final_prompt", ""),
        ("negative_embeddings", "final_negative_prompt", " (negative)"),
    ):
        names = provenance.get(key)
        prompt = str(prompt_info.get(prompt_key) or "")
        for name in names if isinstance(names, list) else ():
            if text := str(name).strip():
                embeddings.append(f"{text} @ {_embedding_weight(text, prompt)}{label}")
    add(FACTOR_EMBEDDING, *embeddings)

    sampler = str(stage.get("sampler_name") or config.get("sampler_name") or "")
    scheduler = str(stage.get("scheduler") or "")
    pair = f"{sampler}{SAMPLER_SCHEDULER_SEPARATOR}{scheduler}"
    add(FACTOR_SAMPLER, pair if sampler and scheduler else sampler)
    add(FACTOR_STEPS, _number(stage.get("steps")))
    add(FACTOR_CFG, _number(stage.get("cfg_scale")))
    pack_row = ""
    if source.get("kind") == "prompt_pack":
        add(FACTOR_PACK, str(source.get("display_name") or source.get("id") or ""))
        row = source.get("row_index")
        if source.get("id") and type(row) is int:
            pack_row = f"{source['id']}#{row}"

    batch = _mapping(_mapping(provenance.get("metadata")).get("batch"))
    engine, workflow = _video_engine(job)
    return JobFacts(
        model=checkpoint_key(model_name),
        model_name=model_name,
        factors=factors,
        batch_id=str(batch.get("batch_id") or "") if batch.get("name") else "",
        batch_name=str(batch.get("name") or ""),
        engine=engine,
        workflow=workflow,
        pack_row=pack_row,
    )


def _video_engine(job: Mapping[str, Any]) -> tuple[str, str]:
    """``(engine, workflow)`` of a clip's job: the video stage and its backend, and the workflow id."""

    stages = job.get("stages")
    listed = [_mapping(stage) for stage in stages] if isinstance(stages, list) else []
    stage_type = next(
        (str(stage["stage_type"]) for stage in listed if stage.get("stage_type") in _VIDEO_STAGES),
        "",
    )
    config = _mapping(job.get("config")) or _mapping(_mapping(job.get("workload")).get("config"))
    video = _mapping(config.get("video_workflow"))
    if not stage_type and video:
        stage_type = "video_workflow"
    if not stage_type:
        return "", ""
    execution = _mapping(video.get("video_execution"))
    backend = str(video.get("backend_id") or execution.get("backend_id") or "")
    engine = f"{stage_type} / {backend}" if backend else stage_type
    workflow = str(video.get("workflow_id") or "") if stage_type == "video_workflow" else stage_type
    return engine, workflow


# -- intervals ----------------------------------------------------------------------------------------------------


def _wilson(successes: int, total: int, z: float) -> tuple[float, float]:
    share = successes / total
    spread = z * z / total
    centre = (share + spread / 2) / (1 + spread)
    half = z * math.sqrt(share * (1 - share) / total + spread / (4 * total)) / (1 + spread)
    return centre - half, centre + half


def difference_interval(
    first: tuple[int, int], second: tuple[int, int], *, z: float
) -> tuple[float, float]:
    """Newcombe's score interval for ``p1 - p2``; each argument is ``(successes, total)`` with ``total > 0``."""

    p1, p2 = first[0] / first[1], second[0] / second[1]
    low1, high1 = _wilson(*first, z)
    low2, high2 = _wilson(*second, z)
    delta = p1 - p2
    return (
        delta - math.sqrt((p1 - low1) ** 2 + (high2 - p2) ** 2),
        delta + math.sqrt((high1 - p1) ** 2 + (p2 - low2) ** 2),
    )


def _z_for(comparisons: int) -> float:
    return NormalDist().inv_cdf(1 - (1 - CONFIDENCE) / (2 * max(1, comparisons)))


def enough_to_compare(option: Counts, rest: Counts) -> bool:
    return option.decided >= MIN_IMAGES_PER_SIDE and rest.decided >= MIN_IMAGES_PER_SIDE


def _compare(option: Counts, rest: Counts, z: float) -> tuple[str, Signals]:
    """The keep and favourite rates whose difference interval excludes zero, as text and as data."""

    if not enough_to_compare(option, rest):
        return NOT_ENOUGH, ()
    parts = []
    signals = []
    for label, mine, theirs in (
        ("kept", option.kept, rest.kept),
        ("favourites", option.favorites, rest.favorites),
    ):
        low, high = difference_interval((mine, option.decided), (theirs, rest.decided), z=z)
        if low > 0 or high < 0:
            delta = 100 * (mine / option.decided - theirs / rest.decided)
            parts.append(f"{label} {delta:+.0f} pts ({100 * low:+.0f} to {100 * high:+.0f})")
            signals.append((label, 1 if delta > 0 else -1))
    return "; ".join(parts) or NOT_ENOUGH, tuple(signals)


#: The needed-fixing share's label, and the prefix that marks a keep positive's share.
NEEDED_FIXING = "needed fixing"
_KEEP_PREFIX = "+"
_Share = tuple[str, tuple[int, int], tuple[int, int]]


def _share_tests(option: Counts, rest: Counts) -> list[_Share]:
    """``(name, option (named, of), rest (named, of))`` for every share both sides have enough images for.

    A reason's share is of the deletes (or keeps) that named any reason, so an image without one changes nothing; the
    needed-fixing share is of all keeps.
    """

    tests: list[_Share] = []
    for prefix, mine, theirs, of_mine, of_theirs in (
        (
            "",
            option.delete_reasons,
            rest.delete_reasons,
            option.reasoned_deletes,
            rest.reasoned_deletes,
        ),
        (
            _KEEP_PREFIX,
            option.keep_reasons,
            rest.keep_reasons,
            option.reasoned_keeps,
            rest.reasoned_keeps,
        ),
    ):
        if of_mine < MIN_IMAGES_PER_SIDE or of_theirs < MIN_IMAGES_PER_SIDE:
            continue
        named, named_rest = dict(mine), dict(theirs)
        for reason in sorted(set(named) | set(named_rest)):
            tests.append(
                (
                    f"{prefix}{reason}",
                    (named.get(reason, 0), of_mine),
                    (named_rest.get(reason, 0), of_theirs),
                )
            )
    if option.kept >= MIN_IMAGES_PER_SIDE and rest.kept >= MIN_IMAGES_PER_SIDE:
        tests.append(
            (NEEDED_FIXING, (option.needed_fixing, option.kept), (rest.needed_fixing, rest.kept))
        )
    return tests


def _describe_shares(tests: Sequence[_Share], z: float, label: Callable[[str], str]) -> str:
    parts = []
    for name, mine, theirs in tests:
        low, high = difference_interval(mine, theirs, z=z)
        if low > 0 or high < 0:
            delta = 100 * (mine[0] / mine[1] - theirs[0] / theirs[1])
            if name == NEEDED_FIXING:
                shown = name
            elif name.startswith(_KEEP_PREFIX):
                shown = f"{label(name.removeprefix(_KEEP_PREFIX))} (keep)"
            else:
                shown = label(name)
            parts.append(f"{shown} {delta:+.0f} pts ({100 * low:+.0f} to {100 * high:+.0f})")
    return "; ".join(parts) or NOT_ENOUGH


# -- aggregation --------------------------------------------------------------------------------------------------


class _Tally:
    def __init__(self) -> None:
        self.kept = self.deleted = self.favorites = 0
        self.tags: Counter[str] = Counter()
        self.reasoned_deletes = self.reasoned_keeps = self.needed_fixing = 0
        self.delete_reasons: Counter[str] = Counter()
        self.keep_reasons: Counter[str] = Counter()

    def add(self, decision: Decision) -> None:
        reasons = set(decision.reasons)
        if decision.disposition == "retain":
            self.kept += 1
            self.favorites += int(decision.favorite)
            self.needed_fixing += int(decision.lane == REWORK_LANE)
            self.reasoned_keeps += int(bool(reasons))
            self.keep_reasons.update(reasons)
        else:
            self.deleted += 1
            self.reasoned_deletes += int(bool(reasons))
            self.delete_reasons.update(reasons)
        self.tags.update(set(decision.tags))

    def counts(self) -> Counts:
        return Counts(
            self.kept,
            self.deleted,
            self.favorites,
            tuple(self.tags.most_common()),
            self.reasoned_deletes,
            _ordered(self.delete_reasons),
            self.reasoned_keeps,
            _ordered(self.keep_reasons),
            self.needed_fixing,
        )


def _ordered(counter: Counter[str]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted(counter.items(), key=lambda item: (-item[1], item[0])))


def _minus(
    whole: tuple[tuple[str, int], ...], part: tuple[tuple[str, int], ...]
) -> tuple[tuple[str, int], ...]:
    left = Counter(dict(whole))
    left.subtract(dict(part))
    return _ordered(+left)


def _rest(population: Counts, option: Counts) -> Counts:
    return Counts(
        population.kept - option.kept,
        population.deleted - option.deleted,
        population.favorites - option.favorites,
        (),
        population.reasoned_deletes - option.reasoned_deletes,
        _minus(population.delete_reasons, option.delete_reasons),
        population.reasoned_keeps - option.reasoned_keeps,
        _minus(population.keep_reasons, option.keep_reasons),
        population.needed_fixing - option.needed_fixing,
    )


def _rows(
    population: _Tally, options: Mapping[str, _Tally], label: Callable[[str], str] = str
) -> tuple[OptionRow, ...]:
    """Each option compared with the rest of its group, corrected for the number of comparisons made.

    The keep and favourite rates are one family of tests and the reason shares another (REVIEW-LANES); each is
    corrected for its own number of comparisons.
    """

    total = population.counts()
    counted = {name: tally.counts() for name, tally in options.items()}
    comparable = sum(
        1 for counts in counted.values() if enough_to_compare(counts, _rest(total, counts))
    )
    z = _z_for(2 * comparable)  # keep and favourite rate are both tested
    shares = {name: _share_tests(counts, _rest(total, counts)) for name, counts in counted.items()}
    z_shares = _z_for(sum(len(tests) for tests in shares.values()))
    rows = []
    for name, counts in sorted(
        counted.items(), key=lambda item: (-item[1].decided, item[0].lower())
    ):
        difference, signals = _compare(counts, _rest(total, counts), z)
        rows.append(
            OptionRow(
                name,
                counts,
                difference,
                _describe_shares(shares[name], z_shares, label),
                signals,
            )
        )
    return tuple(rows)


def build_report(
    decisions: Sequence[Decision],
    facts: Mapping[str, JobFacts],
    *,
    published: Collection[str] | None = None,
    labels: Mapping[str, str] | None = None,
    reworks: Iterable[Mapping[str, Any]] = (),
) -> Report:
    """Aggregate current decisions. ``facts`` is keyed by job id; ``published`` holds published image digests.

    ``labels`` names reason ids in the share descriptions (``reason_labels``); an id it lacks is shown as it is.
    """

    label = _labeller(labels)
    images = [decision for decision in decisions if not decision.video]
    overall = _Tally()
    unjoined = 0
    model_population = _Tally()
    models: dict[str, _Tally] = {}
    names: dict[str, str] = {}
    model_totals: dict[str, _Tally] = {}
    factor_population: dict[tuple[str, str], _Tally] = {}
    factor_options: dict[tuple[str, str], dict[str, _Tally]] = {}
    batch_population = _Tally()
    batches: dict[str, _Tally] = {}
    batch_names: dict[str, str] = {}

    for decision in images:
        overall.add(decision)
        found = facts.get(decision.job_id)
        stamped = _mapping(decision.batch)
        batch_id = (found.batch_id if found else "") or str(stamped.get("batch_id") or "")
        if batch_id:
            batch_names.setdefault(
                batch_id, (found.batch_name if found else "") or str(stamped.get("name") or "")
            )
            batch_population.add(decision)
            batches.setdefault(batch_id, _Tally()).add(decision)
        if found is None:
            unjoined += 1
            continue
        key = found.model or checkpoint_key(decision.model)
        names.setdefault(key, found.model_name or checkpoint_stem(decision.model) or UNKNOWN_MODEL)
        model_population.add(decision)
        models.setdefault(key, _Tally()).add(decision)
        model_totals.setdefault(key, _Tally()).add(decision)
        for factor, options in found.factors.items():
            group = (key, factor)
            factor_population.setdefault(group, _Tally()).add(decision)
            listed = factor_options.setdefault(group, {})
            for option in options:
                listed.setdefault(option, _Tally()).add(decision)

    by_model: dict[str, dict[str, tuple[OptionRow, ...]]] = {}
    for (key, factor), tallies in sorted(factor_options.items()):
        # A LoRA or embedding is compared with the model's images without it, so the population is every image of
        # the model; other factors compare among the images that have the factor at all.
        population = (
            model_totals[key]
            if factor in (FACTOR_LORA, FACTOR_EMBEDDING)
            else factor_population[(key, factor)]
        )
        by_model.setdefault(names[key], {})[factor] = _rows(population, tallies, label)

    batch_labels: dict[str, str] = {}
    for batch_id in batches:
        name = batch_names.get(batch_id) or batch_id
        shown = name if name not in batch_labels else f"{name} ({batch_id[:8]})"
        batch_labels[shown] = batch_id

    undecided = None
    if published is not None:
        decided = {
            digest for decision in decisions for digest in (decision.digest, *decision.members)
        }
        undecided = len(set(published) - decided)
    return Report(
        overall=overall.counts(),
        unjoined=unjoined,
        videos=len(decisions) - len(images),
        undecided=undecided,
        models=_rows(model_population, {names[key]: tally for key, tally in models.items()}, label),
        by_model=by_model,
        batches=_rows(
            batch_population, {name: batches[bid] for name, bid in batch_labels.items()}, label
        ),
        clips=_clip_rows(decisions, facts),
        labels=dict(labels or {}),
        reworks=rework_counts(reworks, decisions),
    )


@dataclass(frozen=True)
class MatchedModelRow:
    """One model against the others on the same batch and PromptPack row (LOOP-1)."""

    option: str
    #: This model's decisions on the pack rows another model also has decisions on.
    counts: Counts
    #: The other models' decisions on those same pack rows.
    rest: Counts
    difference: str = NOT_ENOUGH
    signals: Signals = ()


def matched_model_rows(
    decisions: Sequence[Decision], facts: Mapping[str, JobFacts]
) -> tuple[MatchedModelRow, ...]:
    """The model rows within matched packs x models batches: same batch and same PromptPack row, and each model
    counted only where a rival also appears. A model with no matched picture has no row.

    This removes a difference that comes from which packs each model was queued with. It does not weight the pack
    rows, so very unequal numbers of decided pictures per row can still shift a rate.
    """

    cells: dict[tuple[str, str], dict[str, list[Decision]]] = {}
    names: dict[str, str] = {}
    for decision in decisions:
        found = facts.get(decision.job_id)
        if decision.video or found is None:
            continue
        key = found.model or checkpoint_key(decision.model)
        names.setdefault(key, found.model_name or checkpoint_stem(decision.model) or UNKNOWN_MODEL)
        batch_id = found.batch_id or str(_mapping(decision.batch).get("batch_id") or "")
        if key and batch_id and found.pack_row:
            cells.setdefault((batch_id, found.pack_row), {}).setdefault(key, []).append(decision)

    mine: dict[str, _Tally] = {}
    theirs: dict[str, _Tally] = {}
    for cell in cells.values():
        if len(cell) < 2:
            continue
        for key in cell:
            for other, listed in cell.items():
                tally = (mine if other == key else theirs).setdefault(key, _Tally())
                for decision in listed:
                    tally.add(decision)
    pairs = {key: (mine[key].counts(), theirs[key].counts()) for key in mine}
    z = _z_for(2 * sum(enough_to_compare(option, rest) for option, rest in pairs.values()))
    return tuple(
        MatchedModelRow(names[key], option, rest, *_compare(option, rest, z))
        for key, (option, rest) in sorted(
            pairs.items(), key=lambda item: (-item[1][0].decided, names[item[0]].lower())
        )
    )


def _clip_rows(decisions: Sequence[Decision], facts: Mapping[str, JobFacts]) -> tuple[ClipRow, ...]:
    """Clip decisions counted by the engine and workflow of their job (``unknown`` when it is not found)."""

    tallies: dict[tuple[str, str], _Tally] = {}
    for decision in decisions:
        if not decision.video:
            continue
        found = facts.get(decision.job_id)
        engine = (found.engine if found else "") or UNKNOWN_ENGINE
        workflow = (found.workflow if found else "") or "-"
        tallies.setdefault((engine, workflow), _Tally()).add(decision)
    rows = [
        ClipRow(engine, workflow, tally.counts()) for (engine, workflow), tally in tallies.items()
    ]
    return tuple(sorted(rows, key=lambda row: (-row.counts.decided, row.engine, row.workflow)))


def _labeller(labels: Mapping[str, str] | None) -> Callable[[str], str]:
    known = dict(labels or {})
    return lambda entry: known.get(entry) or entry


def load_report(
    records_path: str | os.PathLike[str],
    read_snapshots: Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]],
    *,
    published: Collection[str] | None = None,
    labels: Mapping[str, str] | None = None,
) -> Report:
    """Decisions, joined by job id through ``read_snapshots``, aggregated. Blocking; call from a worker."""

    decisions = read_current_decisions(records_path)
    job_ids = sorted({d.job_id for d in decisions if d.job_id})
    facts = {job_id: job_facts(snapshot) for job_id, snapshot in read_snapshots(job_ids).items()}
    report = build_report(
        decisions,
        facts,
        published=published,
        labels=labels,
        reworks=read_rework_results(records_path),
    )
    try:
        from src.learning.clip_review_tallies import load_clip_review_report

        return replace(report, clip_reviews=load_clip_review_report(str(records_path)))
    except OSError:
        return report


# -- text ---------------------------------------------------------------------------------------------------------


def percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def tag_text(counts: Counts) -> str:
    return ", ".join(f"{tag} {count}" for tag, count in counts.tags)


def reason_text(
    named: Sequence[tuple[str, int]], of: int, labels: Mapping[str, str] | None = None
) -> str:
    """``Hands 12 (40%), Face 5 (17%)``: each reason's count and share of the decisions that named one."""

    label = _labeller(labels)
    return ", ".join(f"{label(entry)} {count} ({percent(count, of)})" for entry, count in named)


def fixing_text(counts: Counts) -> str:
    return percent(counts.needed_fixing, counts.kept) if counts.kept else "-"


def summary_lines(report: Report) -> list[str]:
    overall = report.overall
    lines = [
        f"{overall.decided} images decided: kept {overall.kept} ({percent(overall.kept, overall.decided)}), "
        f"deleted {overall.deleted}, favourites {overall.favorites} "
        f"({percent(overall.favorites, overall.decided)}).",
        f"Joined to a job: {report.joined} of {overall.decided}.",
    ]
    if report.undecided is not None:
        lines[-1] += f" Published and still undecided: {report.undecided}."
    if report.videos:
        lines[-1] += f" Video decisions (not included): {report.videos}."
    if overall.tags:
        lines.append(f"Reason tags: {tag_text(overall)}.")
    if overall.reasoned_deletes:
        lines.append(
            f"Delete reasons ({overall.reasoned_deletes} deletes named one): "
            f"{reason_text(overall.delete_reasons, overall.reasoned_deletes, report.labels)}."
        )
    if overall.reasoned_keeps:
        lines.append(
            f"Keep reasons ({overall.reasoned_keeps} keeps named one): "
            f"{reason_text(overall.keep_reasons, overall.reasoned_keeps, report.labels)}."
        )
    if overall.kept:
        lines.append(
            f"Kept into Rework (needed fixing): {overall.needed_fixing} of {overall.kept} keeps "
            f"({fixing_text(overall)}). They count as keeps."
        )
    if (made := report.reworks).jobs:
        lines.append(
            f"Re-works finished: {made.jobs} of {made.sources} pictures ({made.failed} failed or "
            f"cancelled; {made.decided_sources} of the pictures had a decision first). Their results: "
            f"kept {made.kept}, deleted {made.deleted}, not decided {made.undecided}."
        )
    return [*lines, *report.suggestions]


def reason_labels(lists: Any) -> dict[str, str]:
    """``id -> label`` of every reason a ``ReviewLists`` has, hidden and retired ones included."""

    return {str(entry.id): str(entry.label) for entry in getattr(lists, "reasons", ())}
