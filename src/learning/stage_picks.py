"""REVIEW-LANES: "which version you kept". Stage picks from phone and desktop stage-pair decisions (design section 7).

When a job makes a picture in stages (txt2img → ADetailer → upscale), the owner decides its versions together: keep the
final, keep an earlier version (the others are set aside), keep both, or neither. Each such decision is one **job**
here, read from the current disposition rows' ``review_pair`` (its group, role and the member's stage order, which the
PC writes). This counts, per stage path and per ADetailer profile, how often the earlier version was kept over the
final: the evidence that ADetailer (or the upscale) made a picture worse, which review never gave before.

* ``final`` / ``earlier``: one version was kept and the rest set aside;
* ``both``: every version was kept; ``neither``: every version was deleted.

The share is ``earlier / (earlier + final)``. Each option is compared with the rest with the LEARN-JOIN rule
(Newcombe interval, Bonferroni over the options, at least 30 picks on each side), else "not enough yet".

Rows written before stage pairs, where each stage image was decided on its own, are left as they are: such a job is
counted once in ``separate_jobs``, by its final's decision, and never as a pick.

Read-only and observational, like ``decision_rates``: nothing here writes or feeds a recommendation or score. The
LOOP-1 digest (``learning_digest``) lists a difference as a finding; it makes no proposal from it.
Tk-free; no I/O beyond :func:`read_stage_picks`.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist
from typing import Any

from src.learning.decision_rates import (
    CONFIDENCE,
    COUNTED,
    DISPOSITION_RECORD_KIND,
    MIN_IMAGES_PER_SIDE,
    NOT_ENOUGH,
    difference_interval,
)
from src.learning.learning_record import REVIEW_PAIR_KEY

FINAL_KEPT = "final"
EARLIER_KEPT = "earlier"
BOTH_KEPT = "both"
NEITHER_KEPT = "neither"
#: The stages a job's versions of one picture can come from (``src/review/stage_groups.py``).
_IMAGE_STAGES = ("txt2img", "img2img", "adetailer", "upscale")
NO_PROFILE = "(no ADetailer)"


@dataclass(frozen=True)
class StagePick:
    """How one job's versions of one picture were decided."""

    group: str
    outcome: str
    stage_path: str
    job_id: str = ""
    #: The stage of the version that was kept, for ``final`` and ``earlier``.
    kept_stage: str = ""


@dataclass(frozen=True)
class PickCounts:
    final: int = 0
    earlier: int = 0
    both: int = 0
    neither: int = 0

    @property
    def picks(self) -> int:
        """Jobs where one version was kept over the others."""

        return self.final + self.earlier

    @property
    def jobs(self) -> int:
        return self.final + self.earlier + self.both + self.neither


@dataclass(frozen=True)
class PickRow:
    option: str
    counts: PickCounts
    #: How the earlier-version share compares with the rest, or ``NOT_ENOUGH``.
    difference: str = NOT_ENOUGH


@dataclass(frozen=True)
class StagePickReport:
    overall: PickCounts
    by_stage_path: tuple[PickRow, ...]
    by_adetailer_profile: tuple[PickRow, ...]
    #: Jobs decided before stage pairs, one image at a time: counted once each, by the final's decision.
    separate_jobs: int = 0
    separate_final_kept: int = 0


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _current_rows(rows: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The last disposition row per image, in append order."""

    latest: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        metadata = _mapping(row.get("metadata") if isinstance(row, Mapping) else None)
        if metadata.get("record_kind") != DISPOSITION_RECORD_KIND:
            continue
        digest = str(metadata.get("artifact_sha256") or "").strip().lower()
        if digest:
            latest.pop(digest, None)
            latest[digest] = row
    return [
        row
        for row in latest.values()
        if str(row["metadata"].get("review_disposition") or "") in COUNTED
    ]


def stage_picks(rows: Iterable[Mapping[str, Any]]) -> tuple[list[StagePick], int, int]:
    """``(picks, separate jobs, separate jobs whose final was kept)`` from evidence rows in append order."""

    groups: dict[str, list[Mapping[str, Any]]] = {}
    unpaired: dict[str, list[Mapping[str, Any]]] = {}
    for row in _current_rows(rows):
        metadata = row["metadata"]
        group = str(_mapping(metadata.get(REVIEW_PAIR_KEY)).get("group") or "")
        if group:
            groups.setdefault(group, []).append(metadata)
            continue
        job_id = str(metadata.get("source_job_id") or "").strip()
        if job_id and str(metadata.get("stage") or "") in _IMAGE_STAGES:
            unpaired.setdefault(job_id, []).append(metadata)
    picks = [pick for group, members in groups.items() if (pick := _pick(group, members))]
    separate = kept = 0
    for members in unpaired.values():
        stages = {str(member.get("stage")) for member in members}
        if len(stages) < 2:
            continue
        separate += 1
        final = max(members, key=lambda member: _IMAGE_STAGES.index(str(member.get("stage"))))
        kept += final.get("review_disposition") == "retain"
    return picks, separate, kept


def _pick(group: str, members: Sequence[Mapping[str, Any]]) -> StagePick | None:
    pairs = [_mapping(member.get(REVIEW_PAIR_KEY)) for member in members]
    roles = {str(pair.get("role") or "") for pair in pairs}
    stage_path = next((str(pair["stage_path"]) for pair in pairs if pair.get("stage_path")), "")
    job_id = next((str(m.get("source_job_id")) for m in members if m.get("source_job_id")), "")
    kept = [
        (member, pair)
        for member, pair in zip(members, pairs, strict=True)
        if member.get("review_disposition") == "retain"
    ]
    if not kept:
        outcome = NEITHER_KEPT if "neither" in roles else ""
        return StagePick(group, outcome, stage_path, job_id) if outcome else None
    if len(kept) > 1 or "both" in roles:
        return StagePick(group, BOTH_KEPT, stage_path, job_id)
    member, pair = kept[0]
    order, total = pair.get("order"), pair.get("of")
    if type(order) is not int or type(total) is not int or "superseded" not in roles:
        return None  # a kept member whose place is unknown, or nothing set aside: not a pick
    outcome = FINAL_KEPT if order == total else EARLIER_KEPT
    return StagePick(group, outcome, stage_path, job_id, str(pair.get("stage") or ""))


def adetailer_profile(snapshot: Mapping[str, Any]) -> str:
    """The ADetailer profile of a job's NJR snapshot (its face mode, else its detector), or ``NO_PROFILE``."""

    job = _mapping(snapshot.get("normalized_job")) or snapshot
    config = _mapping(_mapping(_mapping(job.get("workload")).get("config")).get("adetailer"))
    stages = job.get("stages")
    for stage in stages if isinstance(stages, list) else []:
        if _mapping(stage).get("stage_type") == "adetailer":
            config = {**_mapping(_mapping(stage).get("extra")), **config}
    profile = str(config.get("face_mode") or config.get("adetailer_model") or "").strip()
    return profile or NO_PROFILE


class _Tally:
    def __init__(self) -> None:
        self.counts = {FINAL_KEPT: 0, EARLIER_KEPT: 0, BOTH_KEPT: 0, NEITHER_KEPT: 0}

    def add(self, pick: StagePick) -> None:
        self.counts[pick.outcome] += 1

    def frozen(self) -> PickCounts:
        return PickCounts(**self.counts)


def _z_for(comparisons: int) -> float:
    return NormalDist().inv_cdf(1 - (1 - CONFIDENCE) / (2 * max(1, comparisons)))


def _describe(option: PickCounts, rest: PickCounts, z: float) -> str:
    if option.picks < MIN_IMAGES_PER_SIDE or rest.picks < MIN_IMAGES_PER_SIDE:
        return NOT_ENOUGH
    low, high = difference_interval((option.earlier, option.picks), (rest.earlier, rest.picks), z=z)
    if low > 0 or high < 0:
        delta = 100 * (option.earlier / option.picks - rest.earlier / rest.picks)
        return f"earlier kept {delta:+.0f} pts ({100 * low:+.0f} to {100 * high:+.0f})"
    return NOT_ENOUGH


def _rows(population: PickCounts, options: Mapping[str, _Tally]) -> tuple[PickRow, ...]:
    z = _z_for(len(options))
    found = []
    for name, tally in sorted(options.items()):
        counts = tally.frozen()
        rest = PickCounts(
            population.final - counts.final,
            population.earlier - counts.earlier,
            population.both - counts.both,
            population.neither - counts.neither,
        )
        found.append(
            PickRow(name, counts, _describe(counts, rest, z) if len(options) > 1 else NOT_ENOUGH)
        )
    return tuple(found)


def build_stage_pick_report(
    picks: Sequence[StagePick],
    profiles: Mapping[str, str] | None = None,
    *,
    separate_jobs: int = 0,
    separate_final_kept: int = 0,
) -> StagePickReport:
    """Aggregate. ``profiles`` maps a job id to its ADetailer profile (``adetailer_profile``)."""

    overall = _Tally()
    by_path: dict[str, _Tally] = {}
    by_profile: dict[str, _Tally] = {}
    for pick in picks:
        overall.add(pick)
        by_path.setdefault(pick.stage_path or "(unknown)", _Tally()).add(pick)
        if "adetailer" in pick.stage_path.split("+"):
            profile = (profiles or {}).get(pick.job_id, NO_PROFILE)
            by_profile.setdefault(profile, _Tally()).add(pick)
    population = overall.frozen()
    adetailer = _Tally()
    for tally in by_profile.values():
        for name, value in tally.counts.items():
            adetailer.counts[name] += value
    return StagePickReport(
        overall=population,
        by_stage_path=_rows(population, by_path),
        by_adetailer_profile=_rows(adetailer.frozen(), by_profile),
        separate_jobs=separate_jobs,
        separate_final_kept=separate_final_kept,
    )


def read_stage_picks(
    records_path: str | os.PathLike[str],
    read_snapshots: Callable[[Sequence[str]], Mapping[str, Mapping[str, Any]]] | None = None,
    *,
    read_profiles: Callable[[Sequence[str]], Mapping[str, str]] | None = None,
) -> StagePickReport:
    """Read the evidence file (read-only; unparseable lines skipped) and aggregate. Blocking; call from a worker."""

    def rows() -> Iterable[Mapping[str, Any]]:
        path = Path(records_path)
        if not path.is_file():
            return
        with open(path, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if DISPOSITION_RECORD_KIND not in line:
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, Mapping):
                    yield row

    picks, separate, kept = stage_picks(rows())
    profiles: Mapping[str, str] = {}
    job_ids = sorted({pick.job_id for pick in picks if pick.job_id})
    if read_profiles is not None:
        profiles = read_profiles(job_ids)
    elif read_snapshots is not None:
        profiles = {job: adetailer_profile(snap) for job, snap in read_snapshots(job_ids).items()}
    return build_stage_pick_report(
        picks, profiles, separate_jobs=separate, separate_final_kept=kept
    )


def summary_lines(report: StagePickReport) -> list[str]:
    """Plain lines for a text view."""

    overall = report.overall
    lines = [
        f"Stage pairs: {overall.jobs} jobs; kept the final {overall.final}, an earlier version "
        f"{overall.earlier}, both {overall.both}, neither {overall.neither}."
    ]
    for title, rows in (
        ("By stage path", report.by_stage_path),
        ("By ADetailer profile", report.by_adetailer_profile),
    ):
        if rows:
            lines.append(f"{title}:")
            for row in rows:
                share = (
                    f"{100 * row.counts.earlier / row.counts.picks:.0f}%"
                    if row.counts.picks
                    else "-"
                )
                lines.append(
                    f"  {row.option}: earlier kept {row.counts.earlier} of {row.counts.picks} picks "
                    f"({share}); {row.difference}"
                )
    if report.separate_jobs:
        lines.append(
            f"Decided one image at a time before stage pairs: {report.separate_jobs} jobs, counted once each by "
            f"the final ({report.separate_final_kept} kept)."
        )
    return lines


__all__ = [
    "BOTH_KEPT",
    "EARLIER_KEPT",
    "FINAL_KEPT",
    "NEITHER_KEPT",
    "NO_PROFILE",
    "PickCounts",
    "PickRow",
    "StagePick",
    "StagePickReport",
    "adetailer_profile",
    "build_stage_pick_report",
    "read_stage_picks",
    "stage_picks",
    "summary_lines",
]
