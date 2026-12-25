"""The steps of a character and their runs (CHAR-TRAIN-2A).

Step runs change often, so they are kept beside the character's revisions and not in them::

    characters/<id>/steps/<step>/<run>/run.json

``StepRunStore`` is the only writer of these files. A run names its inputs by SHA-256, so it can be repeated with the same
inputs; the same inputs do not promise the same pictures or weights.

``running`` is never believed from the file: each read works it out from job history through the ``JobLookup`` the
caller passes. A run whose jobs have ended or vanished is not shown as running.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from src.characters import picture_rows
from src.generation_profiles.characters import (
    Character,
    CharacterShelf,
    setup_missing,
    sha256_file,
)
from src.generation_profiles.store import ProfileStoreError, RecipeGone
from src.utils.atomic_io import atomic_write_json

SCHEMA_VERSION = 1
NOT_STARTED = "not_started"
RUNNING = "running"
WAITING = "waiting_for_owner"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"
STATES = (NOT_STARTED, RUNNING, WAITING, DONE, FAILED, CANCELLED)
ENDED_STATES = (DONE, FAILED, CANCELLED)
STALE = "Job history could not be read, so this may be out of date."
_RUN_RE = re.compile(r"^run-(\d{4,})$")

#: Job ids -> job status value (``queued``, ``completed`` ...) for the ids job history still knows.
JobLookup = Callable[[Sequence[str]], Mapping[str, str]]


class StepRefused(ProfileStoreError):
    """A step or a repeat may not start; the message says why. Nothing was written."""


@dataclass(frozen=True)
class CharacterStep:
    step_id: str
    title: str
    #: The owner decides on the result, so finished jobs leave the step waiting for them.
    owner_decides: bool = True
    #: Why the app cannot do this step yet; empty once it is built.
    unavailable: str = ""


SET_UP = "set_up"
STEPS: tuple[CharacterStep, ...] = (
    CharacterStep(SET_UP, "Set up"),
    CharacterStep("reference_sheet", "Reference sheet"),
    CharacterStep(
        "training_stills",
        "Training stills",
    ),
    CharacterStep(
        "training_clips",
        "Training clips",
        unavailable="making the clips is not built; only a video LoRA needs them",
    ),
    CharacterStep(
        "training",
        "Training",
        owner_decides=False,
        unavailable="it waits for a trainer that has passed a test",
    ),
    CharacterStep("test_and_use", "Test and use", unavailable="it waits for the training step"),
)
_BY_ID = {step.step_id: step for step in STEPS}


@dataclass(frozen=True)
class InputFile:
    """A file a run reads. A path inside the character's folder is stored relative to it."""

    path: str
    sha256: str


@dataclass(frozen=True)
class StepInputs:
    character_revision: int
    files: tuple[InputFile, ...] = ()
    plan: Mapping[str, Any] = field(default_factory=dict)
    seeds: tuple[int, ...] = ()
    #: The recipe or trainer commit, and its settings.
    recipe: str = ""
    settings: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StepRun:
    character_id: str
    step: str
    run_id: str
    inputs: StepInputs
    state: str = NOT_STARTED
    job_ids: tuple[str, ...] = ()
    rating_task_id: str = ""
    outputs: tuple[str, ...] = ()
    reason: str = ""
    repeated_from: str = ""
    created_at: str = ""
    updated_at: str = ""
    schema_version: int = SCHEMA_VERSION
    #: CHAR-TRAIN-3B1: what happened to each planned picture, by its plan id (``picture_rows``); the angle pictures too.
    rows: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: CHAR-TRAIN-3B2: the training folders asked for and made from the kept pictures, oldest first (``picture_set``).
    exports: tuple[Mapping[str, Any], ...] = ()

    @classmethod
    def from_dict(cls, data: Any) -> StepRun:
        if not isinstance(data, Mapping) or data.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("not a step run this version can read")
        known = {item.name for item in fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        try:
            inputs = dict(data["inputs"])
            inputs["files"] = tuple(InputFile(**item) for item in inputs["files"])
            inputs["seeds"] = tuple(inputs["seeds"])
            values["inputs"] = StepInputs(**inputs)
            values["job_ids"] = tuple(data["job_ids"])
            values["outputs"] = tuple(data["outputs"])
            values["rows"] = {str(key): dict(row) for key, row in data.get("rows", {}).items()}
            values["exports"] = tuple(dict(one) for one in data.get("exports", ()))
            run = cls(**values)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"not a readable step run: {exc}") from exc
        if run.state not in STATES:
            raise ValueError(f"unknown state {run.state!r}")
        return run


@dataclass(frozen=True)
class StepView:
    """One step as a screen shows it."""

    step: CharacterStep
    state: str
    detail: str = ""
    run: StepRun | None = None


def _current_pictures(run: StepRun, lookup: JobLookup | None, now: str) -> StepRun:
    """The training pictures: made in several batches, so the state comes from the rows and not from the jobs alone."""

    known: Mapping[str, str] | None = None
    if lookup is not None:
        try:
            known = lookup(run.job_ids)
        except (OSError, sqlite3.Error, RuntimeError, ValueError):  # said, never guessed
            known = None
    if known is not None:
        run = replace(run, rows=picture_rows.with_status(run.rows, known, now))
    counts = picture_rows.count(run.rows)
    if counts.queued or counts.sorting:
        state = RUNNING
        reason = f"{counts.queued} pictures still to come; {counts.made} are made."
        if not counts.queued:
            reason = run.reason or "The new pictures are being sorted for To Rate."
        if known is None:
            reason = STALE
    elif counts.unrated:
        state, reason = WAITING, f"{counts.unrated} pictures wait in To Rate."
    elif counts.failed:
        state, reason = FAILED, f"{counts.failed} pictures were not made."
    elif counts.left:
        state, reason = WAITING, f"{counts.left} pictures of the plan are not made yet."
    else:
        state, reason = DONE, ""
    return replace(run, state=state, reason=reason)


def current_run(run: StepRun, lookup: JobLookup | None, now: str = "") -> StepRun:
    """``run`` with a stored ``running`` replaced by what job history says now. Nothing is written."""

    if run.state != RUNNING:
        return run
    if run.rows:
        return _current_pictures(run, lookup, now)
    total = len(run.job_ids)
    if not total:
        return replace(run, state=FAILED, reason="The run stopped before it had any jobs.")
    if lookup is None:
        return replace(run, reason=STALE)
    try:
        known = lookup(run.job_ids)
    except (OSError, sqlite3.Error, RuntimeError, ValueError):  # said, never guessed
        return replace(run, reason=STALE)
    states = [str(known.get(job_id, "missing")) for job_id in run.job_ids]
    if any(state in ("queued", "running") for state in states):
        return replace(run, reason=f"{states.count('completed')} of {total} jobs finished")
    if states.count("completed") == total:
        waits = _BY_ID[run.step].owner_decides
        return replace(run, state=WAITING if waits else DONE, reason="")
    words = {
        "failed": "failed",
        "missing": "are no longer in job history",
        "cancelled": "were cancelled",
    }
    problems = [
        f"{states.count(status)} of {total} jobs {text}"
        for status, text in words.items()
        if status in states
    ]
    cancelled = set(states) <= {"completed", "cancelled"}
    return replace(
        run,
        state=CANCELLED if cancelled else FAILED,
        reason="; ".join(problems) or "The jobs did not finish.",
    )


class StepRunStore:
    """The one writer of step runs, under the same lock as the character records."""

    def __init__(self, shelf: CharacterShelf) -> None:
        self._shelf = shelf

    def _folder(self, character_id: str, step: str) -> Path:
        if step not in _BY_ID or step == SET_UP:
            raise StepRefused(f"'{step}' is not a step that has runs.")
        return self._shelf.home(character_id) / "steps" / step

    def _run_file(self, character_id: str, step: str, run_id: str) -> Path:
        if not _RUN_RE.match(run_id):
            raise StepRefused(f"'{run_id}' is not a run.")
        return self._folder(character_id, step) / run_id / "run.json"

    # ------------------------------------------------------------------ reading

    def _stored(self, character_id: str, step: str, run_id: str) -> StepRun:
        path = self._run_file(character_id, step, run_id)
        try:
            run = StepRun.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise ProfileStoreError(f"{step} {run_id} could not be read: {exc}") from exc
        if (run.character_id, run.step, run.run_id) != (character_id, step, run_id):
            raise ProfileStoreError(f"{step} {run_id} belongs to another run; it was not used.")
        return run

    def load(
        self, character_id: str, step: str, run_id: str, lookup: JobLookup | None = None
    ) -> StepRun:
        return current_run(
            self._stored(character_id, step, run_id), lookup, self._shelf.store.now()
        )

    def _run_ids(self, character_id: str, step: str) -> list[str]:
        folder = self._folder(character_id, step)
        if not folder.is_dir():
            return []
        found = [path.name for path in folder.iterdir() if _RUN_RE.match(path.name)]
        return sorted(found, key=lambda name: int(name[4:]))

    def next_id(self, character_id: str, step: str) -> str:
        """The id the next new run of the step gets."""

        ids = self._run_ids(character_id, step)
        return f"run-{int(ids[-1][4:]) + 1 if ids else 1:04d}"

    def runs(self, character_id: str, step: str, lookup: JobLookup | None = None) -> list[StepRun]:
        """Every readable run of the step, oldest first."""

        found = []
        for run_id in self._run_ids(character_id, step):
            try:
                found.append(self.load(character_id, step, run_id, lookup))
            except ProfileStoreError as exc:
                self._shelf.store._note(str(exc))
        return found

    def overview(self, character: Character, lookup: JobLookup | None = None) -> list[StepView]:
        """The six steps with their state now: set-up from the record, the others from their newest run."""

        missing = setup_missing(character)
        detail = f"still needed: {', '.join(missing)}" if missing else ""
        views = [StepView(STEPS[0], NOT_STARTED if missing else DONE, detail)]
        for step in STEPS[1:]:
            ids = self._run_ids(character.character_id, step.step_id)
            if not ids:
                views.append(StepView(step, NOT_STARTED))
                continue
            try:
                run = self.load(character.character_id, step.step_id, ids[-1], lookup)
            except ProfileStoreError as exc:
                views.append(StepView(step, FAILED, str(exc)))
                continue
            views.append(StepView(step, run.state, run.reason, run))
        return views

    # ------------------------------------------------------------------ writing

    def _write(self, run: StepRun) -> StepRun:
        path = self._run_file(run.character_id, run.step, run.run_id)
        try:
            atomic_write_json(path, asdict(run), indent=2, ensure_ascii=False)
        except (OSError, TypeError, ValueError) as exc:
            raise ProfileStoreError(f"Could not save {run.step} {run.run_id}: {exc}") from exc
        return run

    def require_ready(self, character_id: str) -> Character:
        """The newest revision, or a refusal: no step starts before set-up, with both confirmations, is done."""

        character = self._shelf.latest(character_id)
        if character is None:
            raise RecipeGone("This character is no longer in the list; nothing was started.")
        missing = setup_missing(character)
        if missing:
            raise StepRefused(f"Set-up is not finished. Still needed: {', '.join(missing)}.")
        problems = self._shelf.reference_problems(character)
        if problems:
            raise StepRefused(f"Nothing was started: reference picture {'; '.join(problems)}.")
        return character

    def _new_run(
        self,
        character_id: str,
        step: str,
        inputs: StepInputs,
        repeated_from: str = "",
        replacing: str = "",
        rows: Mapping[str, Mapping[str, Any]] | None = None,
        expect: str = "",
    ) -> StepRun:
        run_id = replacing or self.next_id(character_id, step)
        if replacing and self._stored(character_id, step, replacing).state != NOT_STARTED:
            raise StepRefused(f"{replacing} has already started.")
        if expect and run_id != expect:
            raise StepRefused("This was already started elsewhere. Look at it again.")
        now = self._shelf.store.now()
        return self._write(
            StepRun(
                character_id,
                step,
                run_id,
                inputs,
                repeated_from=repeated_from,
                created_at=now,
                updated_at=now,
                rows=dict(rows or {}),
            )
        )

    def create(
        self,
        character_id: str,
        step: str,
        *,
        files: Iterable[str | Path] = (),
        plan: Mapping[str, Any] | None = None,
        seeds: Iterable[int] = (),
        recipe: str = "",
        settings: Mapping[str, Any] | None = None,
        rows: Mapping[str, Mapping[str, Any]] | None = None,
        replacing: str = "",
        expect: str = "",
    ) -> StepRun:
        """A new run in ``not_started``, with its input files hashed. Refused before set-up is finished.

        ``replacing`` names a run that has not started; the new one takes its place. ``expect`` is the id the
        caller's jobs were made for; when another run took it, nothing is written."""

        home = self._shelf.home(character_id).resolve()
        self._folder(character_id, step)
        self.require_ready(character_id)
        named = []
        for item in files:  # hashed before the lock: an input may be a large file
            path = Path(item).resolve()
            try:
                digest = sha256_file(path)
            except OSError as exc:
                raise StepRefused(f"Nothing was started: {path.name} cannot be read.") from exc
            inside = path.is_relative_to(home)
            named.append(
                InputFile(path.relative_to(home).as_posix() if inside else str(path), digest)
            )
        with self._shelf.store.state.lock:
            character = self.require_ready(character_id)
            inputs = StepInputs(
                character.revision,
                tuple(named),
                dict(plan or {}),
                tuple(seeds),
                recipe,
                dict(settings or {}),
            )
            run = self._new_run(
                character_id, step, inputs, replacing=replacing, rows=rows, expect=expect
            )
        self._shelf.store.state.wrote()
        return run

    def repeat(self, character_id: str, step: str, run_id: str) -> StepRun:
        """A new run with the same inputs; the old one stays. Refused, by name, when an input file is not the same."""

        old = self._stored(character_id, step, run_id)
        problems = []
        for item in old.inputs.files:
            path = self._shelf.home(character_id) / item.path  # an absolute path stays as it is
            try:
                if sha256_file(path) != item.sha256:
                    problems.append(f"{path.name} has changed")
            except FileNotFoundError:
                problems.append(f"{path.name} is missing")
            except OSError:
                problems.append(f"{path.name} cannot be read")
        if problems:
            raise StepRefused(f"This run cannot be repeated: {'; '.join(problems)}.")
        with self._shelf.store.state.lock:
            self.require_ready(character_id)
            planned = {item["id"] for item in old.inputs.plan["items"]} if old.rows else set()
            # Only the plan's own pictures: what was added for gaps belongs to the old run's answers.
            tools = {
                key: {"tool": row.get("tool", "")}
                for key, row in old.rows.items()
                if key in planned
            }
            run = self._new_run(character_id, step, old.inputs, run_id, rows=tools)
        self._shelf.store.state.wrote()
        return run

    def update(
        self,
        character_id: str,
        step: str,
        run_id: str,
        *,
        state: str | None = None,
        job_ids: Iterable[str] | None = None,
        rating_task_id: str | None = None,
        outputs: Iterable[str] | None = None,
        reason: str | None = None,
    ) -> StepRun:
        """Change a run that has not ended. Its inputs never change, and ``running`` needs its job ids."""

        with self._shelf.store.state.lock:
            run = self._stored(character_id, step, run_id)
            if run.state in ENDED_STATES:
                raise StepRefused(f"{run_id} has ended ({run.state}); repeat it instead.")
            changed = replace(
                run,
                state=run.state if state is None else state,
                job_ids=run.job_ids if job_ids is None else tuple(job_ids),
                rating_task_id=run.rating_task_id if rating_task_id is None else rating_task_id,
                outputs=run.outputs if outputs is None else tuple(outputs),
                reason=run.reason if reason is None else reason,
                updated_at=self._shelf.store.now(),
            )
            if changed.state not in STATES:
                raise StepRefused(f"'{changed.state}' is not a state of a run.")
            if changed.state == NOT_STARTED and run.state != NOT_STARTED:
                raise StepRefused(f"{run_id} has already started.")
            if changed.state == RUNNING and not changed.job_ids:
                raise StepRefused("A run cannot be running without its job ids.")
            if run.state == NOT_STARTED and changed.state in (RUNNING, WAITING, DONE):
                self.require_ready(character_id)
            self._write(changed)
        self._shelf.store.state.wrote()
        return changed

    def change_rows(
        self,
        character_id: str,
        step: str,
        run_id: str,
        change: Callable[[dict[str, dict[str, Any]]], str | None],
        *,
        start: bool = False,
    ) -> StepRun:
        """Change the rows of a run under the lock; ``change`` may raise to refuse, and then nothing is written.

        What ``change`` returns is the run's reason (``None`` keeps it). ``start`` is for rows that get jobs: the
        character must be ready, and the run is ``running`` from then on."""

        with self._shelf.store.state.lock:
            run = self._stored(character_id, step, run_id)
            if start:
                self.require_ready(character_id)
            rows = {key: dict(row) for key, row in run.rows.items()}
            said = change(rows)
            jobs = [str(row["job"]) for row in rows.values() if row.get("job")]
            changed = replace(
                run,
                rows=rows,
                state=RUNNING if start else run.state,
                reason=run.reason if said is None else said,
                job_ids=tuple(dict.fromkeys([*run.job_ids, *jobs])),
            )
            if changed == run:
                return run
            changed = replace(changed, updated_at=self._shelf.store.now())
            self._write(changed)
        self._shelf.store.state.wrote()
        return changed

    def change_exports(
        self,
        character_id: str,
        step: str,
        run_id: str,
        change: Callable[[StepRun], Sequence[Mapping[str, Any]]],
    ) -> StepRun:
        """Set the run's exports to what ``change`` returns, under the lock; it may raise to refuse."""

        with self._shelf.store.state.lock:
            run = self._stored(character_id, step, run_id)
            changed = replace(run, exports=tuple(change(run)), updated_at=self._shelf.store.now())
            self._write(changed)
        self._shelf.store.state.wrote()
        return changed


__all__ = [
    "CANCELLED",
    "DONE",
    "FAILED",
    "NOT_STARTED",
    "RUNNING",
    "SET_UP",
    "STATES",
    "STEPS",
    "WAITING",
    "CharacterStep",
    "InputFile",
    "JobLookup",
    "StepInputs",
    "StepRefused",
    "StepRun",
    "StepRunStore",
    "StepView",
    "current_run",
]
