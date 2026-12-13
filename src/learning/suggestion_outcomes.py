"""Were the pictures and clips made from an AI suggestion kept or deleted? (PHONE-AI-RESULTS). Read only, Tk free.

A job queued from a suggestion records ``phone_control.assist.suggestion_id``. Its current Keep / Delete is read with
``decision_rates`` (one unit per image by its bytes, a stage pair once) and set beside the other phone jobs of the same
kind and name since ids were first recorded. "Still undecided" is what the job has published to the phone with no Keep
or Delete. A difference is stated only by the What You Keep rule, and never for clips. Nothing here is written, ranked
or recommended.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from src.learning.decision_rates import (
    NOT_ENOUGH,
    Counts,
    Decision,
    _compare,
    _Tally,
    _z_for,
    enough_to_compare,
)
from src.pipeline.phone_settings_provenance import PHONE_CONTROL_KEY

#: No merged version could record a suggestion id before this day (the job field arrived with PHONE-CONTROL P0a, the
#: phone's AI help that hands out ids a day later), so older jobs are not read at all.
RECORDED_SINCE = "2026-11-28"
#: The suggestion kind of a job whose request the AI event log no longer holds.
UNRECORDED = "unrecorded"
_REQUEST_PREFIX = "phone-"


@dataclass(frozen=True)
class PhoneJob:
    job_id: str
    kind: str
    name: str
    suggestion_id: str = ""


@dataclass(frozen=True)
class Picture:
    """One published file a job made. ``group`` names its stage pair ("" outside one)."""

    digest: str
    group: str = ""
    video: bool = False


@dataclass(frozen=True)
class Side:
    jobs: int = 0
    counts: Counts = field(default_factory=Counts)
    #: ``None`` when what is published could not be read.
    undecided: int | None = 0


@dataclass(frozen=True)
class OutcomeRow:
    kind: str
    name: str
    suggestion: str
    video: bool
    made: Side
    other: Side
    difference: str = ""


def phone_job(job_id: str, snapshot: Mapping[str, object]) -> PhoneJob | None:
    """The job's ``phone_control`` block, or ``None`` when it has none."""

    job = snapshot.get("normalized_job") or snapshot
    block: object = job
    for key in ("provenance", "metadata", PHONE_CONTROL_KEY):
        block = block.get(key) if isinstance(block, Mapping) else None
    if not isinstance(block, Mapping):
        return None
    assist = block.get("assist")
    suggestion = assist.get("suggestion_id") if isinstance(assist, Mapping) else None
    return PhoneJob(
        job_id, str(block.get("kind") or ""), str(block.get("name") or ""), str(suggestion or "")
    )


def suggestion_kinds(events: Iterable[Mapping[str, object]]) -> dict[str, str]:
    """``{suggestion id: kind}`` of the phone's requests the AI event log still holds."""

    found: dict[str, str] = {}
    for record in events:
        request = str(record.get("request_id") or "")
        if record.get("outcome") == "suggestion" and request.startswith(_REQUEST_PREFIX):
            found[request.removeprefix(_REQUEST_PREFIX)] = str(record.get("kind") or UNRECORDED)
    return found


def job_pictures(
    outputs: Mapping[str, Iterable[str]], published: Iterable[tuple[str, str, str, str]]
) -> dict[str, list[Picture]]:
    """Each job's published files: a recorded output path that ends with a published ``rel_path``."""

    by_name: dict[str, list[tuple[str, Picture]]] = {}
    for rel_path, digest, kind, group in published:
        rel = rel_path.replace("\\", "/").casefold()
        picture = Picture(digest, group, kind == "video")
        by_name.setdefault(rel.rsplit("/", 1)[-1], []).append((rel, picture))
    found: dict[str, list[Picture]] = {}
    for job_id, paths in outputs.items():
        for path in paths:
            target = "/" + str(path).replace("\\", "/").casefold().lstrip("/")
            for rel, picture in by_name.get(target.rsplit("/", 1)[-1], ()):
                if target.endswith("/" + rel):
                    found.setdefault(job_id, []).append(picture)
    return found


def _side(
    job_ids: Collection[str],
    video: bool,
    decisions: Mapping[tuple[str, bool], Sequence[Decision]],
    pictures: Mapping[str, Sequence[Picture]] | None,
    decided: Collection[str],
    decided_groups: Collection[str],
) -> Side:
    tally = _Tally()
    for job_id in job_ids:
        for decision in decisions.get((job_id, video), ()):
            tally.add(decision)
    undecided = None
    if pictures is not None:
        undecided = len(
            {
                picture.group or picture.digest
                for job_id in job_ids
                for picture in pictures.get(job_id, ())
                if picture.video == video
                and picture.digest not in decided
                and picture.group not in decided_groups
            }
        )
    return Side(len(job_ids), tally.counts(), undecided)


def outcome_rows(
    jobs: Iterable[PhoneJob],
    decisions: Sequence[Decision],
    kinds: Mapping[str, str],
    pictures: Mapping[str, Sequence[Picture]] | None,
) -> tuple[OutcomeRow, ...]:
    """One row per job kind, name, suggestion kind and media that has a job made from a suggestion."""

    made: dict[tuple[str, str, str], list[str]] = {}
    other: dict[tuple[str, str], list[str]] = {}
    for job in jobs:
        if job.suggestion_id:
            suggestion = kinds.get(job.suggestion_id, UNRECORDED)
            made.setdefault((job.kind, job.name, suggestion), []).append(job.job_id)
        else:
            other.setdefault((job.kind, job.name), []).append(job.job_id)

    by_job: dict[tuple[str, bool], list[Decision]] = {}
    for decision in decisions:
        by_job.setdefault((decision.job_id, decision.video), []).append(decision)
    decided = {digest for d in decisions for digest in (d.digest, *d.members)}
    decided_groups = {
        picture.group
        for listed in (pictures or {}).values()
        for picture in listed
        if picture.group and picture.digest in decided
    }

    rows: list[OutcomeRow] = []
    for (kind, name, suggestion), job_ids in sorted(made.items()):
        sides = []
        for video in (False, True):
            mine = _side(job_ids, video, by_job, pictures, decided, decided_groups)
            if mine.counts.decided or mine.undecided:
                sides.append((video, mine))
        # A job with nothing yet still counts as one made from a suggestion.
        for video, mine in sides or [
            (False, Side(len(job_ids), undecided=_none_or_zero(pictures)))
        ]:
            rest = _side(
                other.get((kind, name), []), video, by_job, pictures, decided, decided_groups
            )
            rows.append(OutcomeRow(kind, name, suggestion, video, mine, rest))

    # The same correction for several comparisons as the What You Keep tables.
    z = _z_for(
        sum(not row.video and enough_to_compare(row.made.counts, row.other.counts) for row in rows)
    )
    return tuple(
        row
        if row.video
        else OutcomeRow(
            row.kind,
            row.name,
            row.suggestion,
            row.video,
            row.made,
            row.other,
            _compare(row.made.counts, row.other.counts, z)[0],
        )
        for row in rows
    )


def _none_or_zero(pictures: object) -> int | None:
    return None if pictures is None else 0


def _text(side: Side) -> str:
    undecided = "unknown" if side.undecided is None else side.undecided
    return f"kept {side.counts.kept}, deleted {side.counts.deleted}, undecided {undecided}"


NO_JOBS = "Jobs made from an AI suggestion: none yet."


def report_lines(rows: Sequence[OutcomeRow]) -> list[str]:
    """The rows of ``python -m tools.ai_suggestion_report``."""

    if not rows:
        return [NO_JOBS]
    lines = [
        "Kept or deleted, jobs made from a suggestion beside phone jobs of the same kind without one:"
    ]
    for row in rows:
        media = "clips" if row.video else "pictures"
        difference = "" if row.video else f"; difference: {row.difference}"
        lines.append(
            f"{row.name or row.kind} ({row.suggestion}), {media}: {row.made.jobs} job(s) with: "
            f"{_text(row.made)}; {row.other.jobs} without: {_text(row.other)}{difference}."
        )
    return lines


def _total(sides: Sequence[Side]) -> Side:
    counts = Counts(
        kept=sum(side.counts.kept for side in sides),
        deleted=sum(side.counts.deleted for side in sides),
    )
    known = [side.undecided for side in sides if side.undecided is not None]
    return Side(0, counts, sum(known) if len(known) == len(sides) else None)


def window_lines(rows: Sequence[OutcomeRow]) -> tuple[str, ...]:
    """One line for pictures and one for clips, for the What You Keep window.

    The totals add the rows up; a difference is only ever a single row's, never one of the mixed totals.
    """

    if not rows:
        return (NO_JOBS,)
    lines = []
    for video, media in ((False, "pictures"), (True, "clips")):
        listed = [row for row in rows if row.video == video]
        if not listed:
            continue
        # Two suggestion kinds of one job name share their "without" side: count it once.
        others = {(row.kind, row.name): row.other for row in listed}
        line = (
            f"Made from an AI suggestion, {media}: {_text(_total([row.made for row in listed]))}. "
            f"Same kinds of phone job without one: {_text(_total(list(others.values())))}."
        )
        if not video:
            stated = [
                f"{row.name or row.kind} ({row.suggestion}) {row.difference}"
                for row in listed
                if row.difference != NOT_ENOUGH
            ]
            line += f" Difference: {'; '.join(stated) or NOT_ENOUGH}."
        lines.append(line)
    return tuple(lines)
