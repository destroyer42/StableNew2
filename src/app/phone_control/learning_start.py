"""LEARNED-2: the pictures a Learned "Test it" card can start from, found on the PC and proven before they are offered.

The phone used to offer any gateway picture of the card's model, and the PC then refused it. Here the PC looks first:
it walks History newest first, takes each finished job's recorded pictures that still exist, are in the phone library
(so the phone can name them) and have the bytes the library recorded, and keeps those ``test_source`` proves (a job
that recorded that file, the embedded fingerprint, an integer seed, a txt2img job under it) on the card's model.
"Pick another" is the next one. Where none is found the card says so instead of offering a test that would fail.

Every picture left out, and every refusal of a picture the phone picked, is logged with one of ``REASONS`` (a closed
set) and the picture's file name and job, so a refusal can be traced. No path is sent to the phone.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.recent_jobs import RecentJobs
from src.app.phone_control.start_proofs import mark_of, proofs_of
from src.utils.checkpoint_identity import checkpoint_key, same_checkpoint

log = logging.getLogger(__name__)

#: How many pictures a card offers, and how many finished jobs one search looks through.
MAX_STARTS = 5
SCAN_JOBS = 300
MAX_LOGGED = 20

NO_FILE = "no_file"  # the recorded file is gone, moved or pruned
NOT_IN_LIBRARY = "not_in_library"  # the phone library does not hold it
CHANGED = "changed"  # its bytes are not what the phone library recorded
NOT_PROVEN = "not_proven"  # History, the embedded identity or the fingerprint does not vouch for it
NO_TXT2IMG = "no_txt2img"  # it cannot be followed back to a txt2img job
NO_SEED = "no_seed"  # the seed was not recorded
OTHER_MODEL = "other_model"  # made with another checkpoint than the card's
REASONS = (NO_FILE, NOT_IN_LIBRARY, CHANGED, NOT_PROVEN, NO_TXT2IMG, NO_SEED, OTHER_MODEL)

_BY_CODE = {
    "source_changed": CHANGED,
    "provenance_unverified": NOT_PROVEN,
    "recipe_not_variable": NO_TXT2IMG,
}

NONE_FOUND = (
    "The PC has no finished picture made with {model} that it can start a test from (its file may be gone, moved or "
    "not in this phone's library). Make a few with it, then come back."
)


@dataclass(frozen=True)
class Start:
    """One proven start picture, as the phone names it."""

    library_id: str
    #: The digest the phone knows the item by: of the bytes that were sent (metadata scrubbed), not of the PC's file.
    sha256: str
    job_id: str
    when: str
    #: Where the PC holds the file (never sent to the phone); the PC's own Test it starts from it.
    path: Path | None = field(default=None, compare=False)
    #: The SHA-256 of the PC's own file (never sent to the phone). Empty: the file was sent as it is.
    file_sha256: str = field(default="", compare=False)

    @property
    def file_digest(self) -> str:
        """The SHA-256 of the PC's file, which is what ``test_source`` and a test's identity are checked against."""

        return self.file_sha256 or self.sha256

    def wire(self) -> dict[str, str]:
        return {"library_id": self.library_id, "sha256": self.sha256, "when": self.when}


def reason_of(code: str) -> str:
    """The closed reason for a refusal ``code`` of ``test_source``."""

    return _BY_CODE.get(code, NOT_PROVEN)


def log_refused(reason: str, path: Path | str, *, job_id: str = "", card: str = "") -> None:
    """One line saying which picture was refused and why (``reason`` is one of ``REASONS``)."""

    assert reason in REASONS, reason
    log.info(
        "Learned test picture refused: reason=%s picture=%s job=%s card=%s",
        reason,
        Path(str(path)).name,
        job_id or "-",
        card or "-",
    )


def _recorded_images(result: Any) -> list[Path]:
    from src.app.site_phone_followup import _recorded_images as recorded

    return sorted(recorded(result), key=str)


def _when(entry: Any) -> str:
    stamp: Any = getattr(entry, "completed_at", None) or getattr(entry, "created_at", None)
    return str(stamp.strftime("%d %b")) if hasattr(stamp, "strftime") else ""


@dataclass(frozen=True)
class _Job:
    """What a search needs of one finished job."""

    job_id: str
    when: str
    #: The snapshot as lower-case text (``None``: it cannot be written as text, so every model may be in it).
    text: str | None
    images: tuple[Path, ...]


def _slim(entry: Any) -> _Job:
    try:
        text = json.dumps(entry.snapshot or {}, default=str).lower()
    except (TypeError, ValueError):
        text = None
    images = tuple(_recorded_images(getattr(entry, "result", None)))
    return _Job(entry.job_id, _when(entry), text, images)


_JOBS: RecentJobs[_Job] = RecentJobs(_slim)


def _txt2img_model_matches(job: _Job, model: str) -> bool:
    """Cheap prefilter: the job's snapshot does not even mention the card's checkpoint."""

    key = checkpoint_key(model)
    return not key or job.text is None or key.lower() in job.text


def _prove(
    context: ControlContext, path: Path, digest: str, model: str, *, job_id: str, written: str
) -> str | None:
    """``None`` when ``path``, listed by the job ``job_id`` whose row was last ``written`` then, can start a test of
    ``model``, else the reason it cannot. A refusal is not kept: what it lacked may have come back."""

    from src.app.phone_control.learning_source import test_source
    from src.learning import phone_experiment as phone

    proofs = proofs_of(context.repository)
    known = proofs.model(path, digest, written)
    if known is not None:
        return None if same_checkpoint(known, model) else OTHER_MODEL
    mark = mark_of(path)
    try:
        source = test_source(context, path, digest)
    except ActionRefused as refused:
        return reason_of(refused.detail)
    except OSError:
        return NO_FILE
    try:
        recipe = phone.picture_recipe(source.record, seed=source.seed, run=source.run)
    except phone.TestRefused:
        return NO_SEED
    made = source.run.txt2img
    # Kept only when this file and this job's row are all the answer came from: not another job's picture, nor a seed
    # that had to be read from another file.
    if (
        not source.earlier
        and source.record.job_id == job_id
        and (made is None or made.seed is not None or made.path == path)
    ):
        proofs.keep_model(path, mark, digest, written, recipe.model)
    return None if same_checkpoint(recipe.model, model) else OTHER_MODEL


def find_starts(
    context: ControlContext,
    model: str,
    *,
    limit: int = MAX_STARTS,
    scan: int = SCAN_JOBS,
    card: str = "",
) -> list[Start] | None:
    """The newest ``limit`` proven start pictures for ``model`` (a checkpoint name), or ``None`` when the PC cannot
    look (no History, library or output folder here)."""

    from src.queue.job_model import JobStatus

    repository, ledger, root = context.repository, context.ledger, context.output_root
    if repository is None or ledger is None or root is None or context.host is None:
        return None
    found: list[Start] = []
    logged = 0
    try:
        entries = _JOBS.read_written(repository, {JobStatus.COMPLETED}, scan)
    except (
        sqlite3.Error,
        OSError,
        ValueError,
    ):  # History cannot be read: "cannot look", not a refusal
        log.warning("Learned start pictures: History could not be read", exc_info=True)
        return None
    proofs = proofs_of(repository)
    for written, entry in entries:
        if len(found) >= limit:
            break
        if not _txt2img_model_matches(entry, model):
            continue
        for path in entry.images:
            reason: str | None
            try:
                relative = path.relative_to(root).as_posix()
            except ValueError:
                relative = ""
            if not path.is_file():
                reason = NO_FILE
            elif not relative or (row := ledger.published_by_path(relative)) is None:
                reason = NOT_IN_LIBRARY
            else:
                # The library row names the bytes that were SENT (metadata scrubbed). The file on disk is compared
                # with its own digest, as ``item_files.resolve_item`` does for every other control.
                public = str(row["sha256"])
                digest = str(ledger.file_digest(str(row["library_id"]), public))
                reason = (
                    CHANGED
                    if proofs.sha256(path) != digest
                    else _prove(context, path, digest, model, job_id=entry.job_id, written=written)
                )
            if reason is None:
                found.append(
                    Start(str(row["library_id"]), public, entry.job_id, entry.when, path, digest)
                )
                break  # one picture a job: the newest jobs differ more than one job's siblings
            if reason != OTHER_MODEL and logged < MAX_LOGGED:
                logged += 1
                log_refused(reason, path, job_id=entry.job_id, card=card)
    return found


class StartFinder:
    """The PC's proven start pictures per model, looked up at most once a ``ttl`` seconds per model. Called with a
    proposal it gives one line per picture (the Suggestions pane); ``starts_of`` gives the pictures themselves."""

    def __init__(self, context: ControlContext, ttl: float = 60.0) -> None:
        self.context = context
        self._ttl = ttl
        self._cache: dict[str, tuple[float, list[Start] | None]] = {}

    def starts_of(self, proposal: Any) -> list[Start] | None:
        import time

        key = checkpoint_key(proposal.model)
        stamp, found = self._cache.get(key, (0.0, None))
        if key not in self._cache or time.monotonic() - stamp > self._ttl:
            found = find_starts(self.context, proposal.model, card=proposal.proposal_id)
            self._cache[key] = (time.monotonic(), found)
        return found

    def __call__(self, proposal: Any) -> list[str] | None:
        found = self.starts_of(proposal)
        if found is None:
            return None
        return [f"{one.when or 'a finished job'} (job {one.job_id[:8]})" for one in found]


def line_provider(context: ControlContext, *, ttl: float = 60.0) -> StartFinder:
    """For the PC's Suggestions pane: ``provider(proposal) -> lines | None``, one line per proven start picture (the
    phone's list)."""

    return StartFinder(context, ttl)


__all__ = [
    "StartFinder",
    "line_provider",
    "MAX_STARTS",
    "NONE_FOUND",
    "REASONS",
    "Start",
    "find_starts",
    "log_refused",
    "reason_of",
]
