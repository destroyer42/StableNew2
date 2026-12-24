"""One step of a character that makes pictures as queue jobs and has them rated in To Rate (CTW-3).

The training pictures (``training_pictures``) and the angle pictures (``angle_pictures``) are both such a step. Each says
which pictures it makes and how it shows them; queueing, taking in results, the sitting and the answers are here.

A row is given its job's id in the run record *before* the job is submitted, under the store's lock. So a double tap, a
second screen or a restart can never queue a picture twice: a row that has a job is not taken again. When the app stopped
between the two writes, the row's job is not in job history and the row is listed as failed, with Retry.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.characters.dataset.faces import NO_CUT_BUCKETS
from src.characters.picture_jobs import plain
from src.characters.picture_rows import (
    FAILED,
    LEFT,
    MADE,
    QUEUED,
    REASONS,
    count,
    failed_words,
    items_of,
    state_of,
    with_status,
)
from src.characters.step_runs import NOT_STARTED, StepRefused, StepRun, StepRunStore
from src.generation_profiles.characters import Character, CharacterShelf, sha256_file
from src.video.video_eval_rating_task import (
    SCHEMA,
    RatingSpecError,
    apply_answers,
    register_rating_task,
    validate_spec,
)

log = logging.getLogger(__name__)
NO_RATING = "These pictures cannot be rated now: the To Rate folder of this PC was not found."
#: What reading job history or scoring a picture can fail with.
READ_ERRORS = (OSError, RuntimeError, ValueError, sqlite3.Error)

ANSWER_FOLDER = "character_answers"
VERDICT, REASON = "verdict", "reason"
KEEP, REJECT = "keep", "reject"
_ENDED = ("completed", "failed", "cancelled")
CHANGED = "The picture plan has changed. Look at it again."

Submit = Callable[[Sequence[Any]], Any]
#: Job ids -> job history entries (``status``, ``result``, ``error_message``) for the ids history still knows.
ReadEntries = Callable[[Sequence[str]], Mapping[str, Any]]
#: A picture and its reference pictures -> how alike the faces are, or ``None`` when it cannot say.
Scorer = Callable[[Path, Sequence[Path]], float | None]


@dataclass(frozen=True)
class Batch:
    """Rows that can be queued now, and their jobs in the same order. Nothing is written yet."""

    character: Character
    run: StepRun
    items: tuple[Mapping[str, Any], ...]
    records: tuple[Any, ...]
    retry: bool = False


class PictureStep:
    """One step whose pictures are made as queue jobs and rated in To Rate. A subclass names the step and its words."""

    step = ""
    #: The first words of the sittings' ids.
    task_prefix = ""
    #: What a sitting is called, and what it asks.
    sitting_name = ""
    rate_text = ""

    def __init__(
        self,
        shelf: CharacterShelf,
        *,
        entries: ReadEntries | None = None,
        rating_folder: Path | None = None,
        output_dir: str = "output",
    ) -> None:
        self.shelf = shelf
        self.runs = StepRunStore(shelf)
        self._entries = entries
        self._ratings = rating_folder
        self._output_dir = output_dir

    # ------------------------------------------------------------------ reading

    def lookup(self, job_ids: Sequence[str]) -> Mapping[str, str]:
        if self._entries is None:
            raise RuntimeError("job history is not connected")
        return {
            job_id: str(getattr(entry.status, "value", entry.status))
            for job_id, entry in self._entries(list(job_ids)).items()
        }

    def newest(self, character_id: str) -> StepRun | None:
        found = self.runs.runs(character_id, self.step, self.lookup)
        return found[-1] if found else None

    def _run(self, character_id: str, run_id: str) -> StepRun:
        run = self.newest(character_id)
        if run is None or run.run_id != run_id or not run.rows:
            raise StepRefused(CHANGED)
        return run

    def _fitted(self, character_id: str, source: Path) -> Path:
        """The picture itself when the edit tool takes its size, else a copy cut to the nearest size it takes."""

        from PIL import Image, ImageOps

        from src.image_backends.comfy_klein_profile import KLEIN_COMFY_EDIT_PROFILE

        sizes = list(KLEIN_COMFY_EDIT_PROFILE.geometries)
        try:
            with Image.open(source) as opened:
                upright = ImageOps.exif_transpose(opened).convert("RGB")
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise StepRefused(f"The reference picture {source.name} cannot be read.") from exc
        if upright.size in sizes:
            return source
        shape = upright.width / upright.height
        size = min(sizes, key=lambda one: abs(one[0] / one[1] - shape))
        folder = self.shelf.home(character_id) / "steps" / self.step / "references"
        target = folder / f"{sha256_file(source)[:16]}-{size[0]}x{size[1]}.png"
        if not target.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            # The upper part is kept: the face is there.
            cut = ImageOps.fit(upright, size, Image.Resampling.LANCZOS, centering=(0.5, 0.15))
            part = target.with_suffix(".part")
            cut.save(part, "PNG")
            part.replace(target)
        return target

    # ------------------------------------------------------------------ a batch

    @staticmethod
    def _check_sources(due: Sequence[Mapping[str, Any]]) -> None:
        """The pictures the jobs start from must still be the ones the plan was made with."""

        hashes = {item["reference"]["path"]: item["reference"]["sha256"] for item in due}
        for name, digest in hashes.items():
            try:
                same = sha256_file(Path(name)) == digest
            except OSError:
                same = False
            if not same:
                raise StepRefused(f"The reference picture {Path(name).name} is gone or changed.")

    def queue(self, batch: Batch, submit: Submit, records: Sequence[Any] | None = None) -> StepRun:
        """Give each row its job, then submit the jobs. ``records`` are the same jobs with a phone request's own ids."""

        jobs = [str(record.job_id) for record in (records or batch.records)]
        ours = dict(zip([item["id"] for item in batch.items], jobs, strict=True))
        run, character_id = batch.run, batch.character.character_id
        planned = {item["id"]: item for item in run.inputs.plan["items"]}
        # A picture that is not the plan's own, or is asked for in other words, stays with its row.
        own = {i["id"]: dict(i) for i in batch.items if i != planned.get(i["id"])}
        before: dict[str, dict[str, Any]] = {}

        def reserve(rows: dict[str, dict[str, Any]]) -> str:
            named = [str(row["job"]) for row in rows.values() if row.get("job")]
            now = self.shelf.store.now()
            live = with_status(rows, self.lookup(named) if named else {}, now)
            wanted = FAILED if batch.retry else LEFT
            if any(state_of(row) == QUEUED for row in live.values()) or any(
                state_of(live.get(key, {})) != wanted for key in ours
            ):
                raise StepRefused("These pictures are already queued. Look at the plan again.")
            number = max(int(row.get("batch", 0)) for row in rows.values()) + 1
            for key, job in ours.items():
                tool = rows[key]["tool"] if key in rows else run.inputs.recipe
                if key in rows:
                    before[key] = rows[key]
                rows[key] = {"tool": tool, "batch": number, "job": job, "at": now}
                if key in own:
                    rows[key]["item"] = own[key]
            return ""

        self.runs.change_rows(character_id, self.step, run.run_id, reserve, start=True)
        try:
            submit(records or batch.records)
        finally:
            # A refusal frees the rows; a stop of the app does not, because the jobs may still be on their way.
            if isinstance(sys.exc_info()[1], Exception):
                self._take_back(character_id, run.run_id, ours, before)
        return self.newest(character_id) or run

    def _take_back(
        self,
        character_id: str,
        run_id: str,
        ours: Mapping[str, str],
        before: Mapping[str, dict[str, Any]],
    ) -> None:
        """Free the rows again, but only when job history can say that none of their jobs was admitted."""

        try:
            if self.lookup(list(ours.values())):
                return
        except READ_ERRORS:  # unknown is not "not admitted"; the rows are then listed with Retry
            log.warning("Job history could not say whether a batch was admitted; its rows stay")
            return

        def change(rows: dict[str, dict[str, Any]]) -> None:
            for key, job in ours.items():
                if rows[key].get("job") == job and key in before:
                    rows[key] = before[key]
                elif rows[key].get("job") == job:
                    del rows[key]

        self.runs.change_rows(character_id, self.step, run_id, change)

    # ------------------------------------------------------------------ results, sittings and answers

    def _more_to_do(self, run: StepRun) -> bool:
        """What a step has to do beside its rows (a training folder, the stored views)."""

        return False

    def _finish(self, run: StepRun) -> None:
        """Do what ``_more_to_do`` found."""

    def needs_sync(self, run: StepRun | None) -> bool:
        """Whether ``sync`` has anything to do; cheap enough for every redraw."""

        if run is None or not run.rows:
            return False
        if any(row.get("status") in _ENDED and not row.get("error") for row in run.rows.values()):
            return True
        if self._more_to_do(run):
            return True
        if self._ratings is None:
            return False
        counts = count(run.rows)
        if counts.sorting and not counts.queued:
            return True
        return any(self._answer_file(task).is_file() for task in self.open_tasks(run))

    def sync(self, character_id: str, scorer: Scorer | None = None) -> StepRun | None:
        """Take in what the jobs made, put an ended batch in To Rate and read the answers. Safe to repeat."""

        run = self.newest(character_id)
        if run is None or not run.rows or run.state == NOT_STARTED:
            return run
        self._take_results(run)
        self._read_answers(run)
        run = self.newest(character_id)
        if run is not None and not count(run.rows).queued:
            for number in sorted({row["batch"] for row in run.rows.values() if row.get("batch")}):
                self._register(run, number, scorer)
        run = self.newest(character_id)
        if run is not None and self._more_to_do(run):
            self._finish(run)
        return self.newest(character_id)

    def _take_results(self, run: StepRun) -> None:
        from src.pipeline.reprocess_builder import extract_reprocess_output_paths

        due = {
            key: row
            for key, row in run.rows.items()
            if row.get("status") in _ENDED and not row.get("error")
        }
        if not due or self._entries is None:
            return
        entries = self._entries([str(row["job"]) for row in due.values()])
        found: dict[str, dict[str, Any]] = {}
        for key, row in due.items():
            entry = entries.get(str(row["job"]))
            if entry is None:
                continue
            if row["status"] != "completed":
                envelope = getattr(entry, "error_envelope", None)
                said = entry.error_message or getattr(envelope, "message", "")
                found[key] = {"error": plain(said, 300) or failed_words(row)}
                continue
            paths = extract_reprocess_output_paths(entry, entry.result)
            try:
                path = Path(paths[-1]).resolve()
                found[key] = {"file": str(path), "sha256": sha256_file(path)}
            except (IndexError, OSError):
                found[key] = {"error": "The job ended, but its picture was not found."}

        def change(rows: dict[str, dict[str, Any]]) -> None:
            for key, values in found.items():
                if rows[key].get("job") == run.rows[key]["job"]:
                    rows[key].update(values)

        self.runs.change_rows(run.character_id, self.step, run.run_id, change)

    def _score(self, run: StepRun, keys: Sequence[str], scorer: Scorer) -> dict[str, float]:
        character = self.shelf.latest(run.character_id)
        if character is None or not character.references:
            return {}
        reference = self.shelf.reference_path(run.character_id, character.references[0])
        found: dict[str, float] = {}
        for key in keys:
            try:
                score = scorer(Path(run.rows[key]["file"]), [reference])
            except READ_ERRORS as error:  # the order is a help; the sitting must come without it
                log.warning("The training pictures are not sorted (%s)", type(error).__name__)
                return {}
            if score is not None:
                found[key] = round(float(score), 4)
        return found

    def task_id(self, run: StepRun, number: int) -> str:
        named = f"{run.character_id}/{run.run_id}/{run.created_at}"
        return f"{self.task_prefix}-{hashlib.sha256(named.encode()).hexdigest()[:12]}-b{number}"

    def _answer_file(self, task_id: str) -> Path:
        return Path(self._ratings or ".") / ANSWER_FOLDER / f"{task_id}.json"

    def _register(self, run: StepRun, number: int, scorer: Scorer | None) -> None:
        """One keep-or-reject sitting for the batch. No score is shown and none rejects a picture."""

        items = {item["id"]: item for item in items_of(run.inputs.plan["items"], run.rows)}
        due = [
            key
            for key, row in run.rows.items()
            if row.get("batch") == number and state_of(row) == MADE and not row.get("task")
        ]
        if not due or self._ratings is None:
            return
        gone = [key for key in due if not Path(run.rows[key]["file"]).is_file()]
        shown = [key for key in due if key not in gone]
        task_id = self.task_id(run, number)
        target = Path(self._ratings) / f"{task_id}.json"
        scores: dict[str, float] = {}
        said = ""
        try:
            if target.is_file():  # registered just before a stop: its own pictures count
                spec = validate_spec(json.loads(target.read_bytes()))
                shown = [item["item_id"] for item in spec.items]
            elif shown:
                sortable = {key for key in shown if items[key]["bucket"] not in NO_CUT_BUCKETS}
                if scorer is not None:
                    scores = self._score(run, sorted(sortable), scorer)
                # Best first, then the ones without a number, then the side views in plan order.
                shown.sort(key=lambda key: (key not in sortable, -scores.get(key, -2.0)))
                register_rating_task(self._sitting(run, number, shown, items), self._ratings)
        except (RatingSpecError, OSError, ValueError) as error:
            log.warning("A training picture sitting was not registered (%s)", error)
            said, shown = f"To Rate did not take the pictures: {plain(error, 200)}", []

        def change(rows: dict[str, dict[str, Any]]) -> str:
            for key in gone:
                rows[key].pop("file", None)
                rows[key]["error"] = "The picture file is gone."
            for key in shown:
                rows[key]["task"] = task_id
                if key in scores:
                    rows[key]["score"] = scores[key]
            return said

        self.runs.change_rows(run.character_id, self.step, run.run_id, change)

    def item_title(self, item: Mapping[str, Any]) -> str:
        """What To Rate calls one picture."""

        raise NotImplementedError

    def _sitting(
        self, run: StepRun, number: int, keys: Sequence[str], items: Mapping[str, Any]
    ) -> dict[str, Any]:
        character = self.shelf.latest(run.character_id)
        name = plain(character.name if character else "", 60) or "Character"
        task_id = self.task_id(run, number)

        def item(key: str) -> dict[str, Any]:
            planned = items[key]
            picture = {"clip_id": "A", "label": "Picture", "path": run.rows[key]["file"]}
            return {"item_id": key, "title": self.item_title(planned), "clips": [picture]}

        return {
            "schema": SCHEMA,
            "task_id": task_id,
            "kind": "choice",
            "title": f"{name}: {self.sitting_name}, batch {number}",
            "instructions": self.rate_text,
            "created_at": self.shelf.store.now(),
            "root": str(Path(self._ratings or ".").resolve()),
            "criteria": [
                {
                    "criterion_id": VERDICT,
                    "label": "Keep or reject?",
                    "type": "enum",
                    "required": True,
                    "options": [
                        {"value": KEEP, "label": "Keep"},
                        {"value": REJECT, "label": "Reject"},
                    ],
                },
                {
                    "criterion_id": REASON,
                    "label": "Why reject? (you may skip this)",
                    "type": "enum",
                    "required": False,
                    "options": [{"value": key, "label": text} for key, text in REASONS.items()],
                },
            ],
            "items": [item(key) for key in keys],
            "result": {"adapter": "answer_file", "path": str(self._answer_file(task_id).resolve())},
        }

    @staticmethod
    def open_tasks(run: StepRun) -> list[str]:
        """The sittings that wait for an answer, oldest batch first."""

        rows = sorted(run.rows.values(), key=lambda row: int(row.get("batch", 0)))
        waiting = [str(row["task"]) for row in rows if row.get("task") and state_of(row) == MADE]
        return list(dict.fromkeys(waiting))

    def _read_answers(self, run: StepRun) -> None:
        if self._ratings is None:
            return
        found: dict[str, dict[str, str]] = {}
        for task in self.open_tasks(run):
            try:
                document = json.loads(self._answer_file(task).read_bytes())
                for answer in document["answers"]:
                    row = run.rows.get(answer["item_id"], {})
                    values = answer["values"]
                    if row.get("task") == task and values[VERDICT] in (KEEP, REJECT):
                        reason = values.get(REASON, "") if values[VERDICT] == REJECT else ""
                        found[answer["item_id"]] = {VERDICT: values[VERDICT], REASON: reason}
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, TypeError) as error:
                log.warning("The answers of %s could not be read (%s)", task, type(error).__name__)

        def change(rows: dict[str, dict[str, Any]]) -> None:
            for key, values in found.items():
                rows[key].update(values)

        if found:
            self.runs.change_rows(run.character_id, self.step, run.run_id, change)

    def sitting(self, run: StepRun, task_id: str) -> Any:
        """The registered sitting, for the PC's own rating window."""

        if self._ratings is None:
            raise StepRefused(NO_RATING)
        if task_id not in self.open_tasks(run):
            raise StepRefused("These pictures no longer wait for an answer.")
        try:
            return validate_spec(json.loads((Path(self._ratings) / f"{task_id}.json").read_bytes()))
        except (OSError, ValueError) as error:
            raise StepRefused("These pictures cannot be opened for rating.") from error

    def answer(
        self, character_id: str, task_id: str, answers: Mapping[str, tuple[str, str]]
    ) -> None:
        """Answers given on the PC: written as the phone's are, so To Rate shows the sitting as rated."""

        run = self.newest(character_id)
        if run is None:
            raise StepRefused("These pictures no longer wait for an answer.")
        given = [
            {
                "item_id": key,
                "clip_id": "",
                "values": {VERDICT: verdict, **({REASON: reason} if reason else {})},
                "notes": "",
            }
            for key, (verdict, reason) in answers.items()
        ]
        apply_answers(self.sitting(run, task_id), given)
        self._read_answers(run)


__all__ = [
    "KEEP",
    "READ_ERRORS",
    "REJECT",
    "Batch",
    "PictureStep",
    "ReadEntries",
    "Scorer",
    "Submit",
]
