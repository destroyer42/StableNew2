"""Make and rate the training pictures of a character (CHAR-TRAIN-3B1): the plan, the batches and the answers.

CHAR-TRAIN-3B2 adds what the kept set lacks, the pictures that fill it, and the training folder (``picture_export``).

The Character Training tab and the phone's Characters page both use ``TrainingPictures`` and draw its ``view``, so they
show the same state in the same words. Nothing here needs a window, a gateway or a GPU: a batch is a list of ordinary
Review edit jobs, which the caller's ``submit`` hands to ``JobService``.

A row is given its job's id in the run record *before* the job is submitted, under the store's lock. So a double tap, a
second screen or a restart can never queue a picture twice: a row that has a job is not taken again. When the app stopped
between the two writes, the row's job is not in job history and the row is listed as failed, with Retry.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from src.characters import picture_export, picture_set
from src.characters.dataset.faces import MAX_REFERENCES, NO_CUT_BUCKETS
from src.characters.dataset.plan import PlanRefused, build_plan
from src.characters.picture_rows import (
    BATCH,
    FAILED,
    FRAMING_LABELS,
    KLEIN,
    LEFT,
    MADE,
    OFF,
    QUEUED,
    REASONS,
    TOOL_LABELS,
    VIEW_LABELS,
    count,
    failed_words,
    in_state,
    items_of,
    row_text,
    state_of,
    table,
    with_status,
)
from src.characters.step_runs import DONE as RUN_DONE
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

STEP = "training_stills"
MADE_CHOICES = (50, 100, 150)
DEFAULT_MADE = 100
ANSWER_FOLDER = "character_answers"
VERDICT, REASON = "verdict", "reason"
KEEP, REJECT = "keep", "reject"
VALUE_MAX = 120
LIST_MAX = 20
OFF_SHOWN = 50
NEXT, RETRY, MISSING = "queue", "retry", "missing"
_ENDED = ("completed", "failed", "cancelled")
_CHANGED = "The picture plan has changed. Look at it again."

# What a new plan varies. The owner can edit the first two before the first batch.
OUTFITS = (
    "wearing a plain white T-shirt and blue jeans",
    "wearing a grey knitted sweater",
    "wearing a navy button-up shirt",
    "wearing a black leather jacket over a white T-shirt",
    "wearing a beige trench coat",
    "wearing a green hooded sweatshirt",
    "wearing a dark formal blazer over a light shirt",
    "wearing a red checked flannel shirt",
)
SETTINGS = (
    "in a bright kitchen",
    "on a quiet city street",
    "in a park with trees",
    "against a plain light grey studio wall",
    "in a book shop",
    "on a sandy beach",
    "in a cafe by the window",
    "in a modern office",
    "on a mountain trail",
    "in a living room with a sofa",
)
LIGHTS = (
    "soft daylight",
    "warm evening light",
    "even studio light",
    "overcast daylight",
    "bright midday sun",
    "warm indoor lamp light",
)
EXPRESSIONS = (
    "a neutral expression",
    "a light smile",
    "a broad smile",
    "a calm and serious expression",
    "a relaxed expression",
    "a thoughtful expression",
)
RATE_TEXT = (
    "Keep: clearly the same person, sharp, the right number of fingers. Reject when in doubt. "
    "Look twice at close-ups and full-body pictures: the edit tool often misses a change of distance, so check that "
    "the picture is what its title says."
)

Submit = Callable[[Sequence[Any]], Any]
#: Job ids -> job history entries (``status``, ``result``, ``error_message``) for the ids history still knows.
ReadEntries = Callable[[Sequence[str]], Mapping[str, Any]]
#: A picture and its reference pictures -> how alike the faces are, or ``None`` when it cannot say.
Scorer = Callable[[Path, Sequence[Path]], float | None]


def plain(text: Any, limit: int) -> str:
    """One line without any word that holds a path of this PC."""

    words = [
        word
        for word in str(text or "").split()
        if "\\" not in word and not re.search(r"(?<![A-Za-z])[A-Za-z]:/", word)
    ]
    return " ".join(words)[:limit].rstrip()


def _klein_item(source: Path, prompt: str) -> Any:
    from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY
    from src.image_backends.image_backend_types import COMFY_IMAGE_BACKEND_ID
    from src.pipeline.reprocess_builder import ReprocessSourceItem

    engine = {"engine": COMFY_IMAGE_BACKEND_ID}
    return ReprocessSourceItem(str(source), prompt, metadata={KLEIN_EDIT_METADATA_KEY: engine})


#: How each tool's source item is made; the rest of a batch is the same for every tool.
BUILDERS: dict[str, Callable[[Path, str], Any]] = {KLEIN: _klein_item}


@dataclass(frozen=True)
class Batch:
    """Rows that can be queued now, and their jobs in the same order. Nothing is written yet."""

    character: Character
    run: StepRun
    items: tuple[Mapping[str, Any], ...]
    records: tuple[Any, ...]
    retry: bool = False


def _traits(character: Character) -> list[str]:
    return [t for t in (*character.traits, character.build_phrase) if t.strip()]


def _items(run: StepRun) -> list[Mapping[str, Any]]:
    return items_of(run.inputs.plan["items"], run.rows)


class TrainingPictures:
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
        found = self.runs.runs(character_id, STEP, self.lookup)
        return found[-1] if found else None

    def _run(self, character_id: str, run_id: str) -> StepRun:
        run = self.newest(character_id)
        if run is None or run.run_id != run_id or not run.rows:
            raise StepRefused(_CHANGED)
        return run

    # ------------------------------------------------------------------ the plan

    def _sources(self, character: Character) -> tuple[list[Path], str]:
        """The approved angles when there are any, else the reference pictures."""

        home = self.shelf.home(character.character_id)
        for run in reversed(self.runs.runs(character.character_id, "reference_sheet")):
            found = [home / name for name in run.outputs] if run.state == RUN_DONE else []
            found = [path for path in found if path.is_file()]
            if found:
                return found[:MAX_REFERENCES], "angles"
        paths = [self.shelf.reference_path(character.character_id, r) for r in character.references]
        return paths[:MAX_REFERENCES], "references"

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
        folder = self.shelf.home(character_id) / "steps" / STEP / "references"
        target = folder / f"{sha256_file(source)[:16]}-{size[0]}x{size[1]}.png"
        if not target.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            # The upper part is kept: the face is there.
            cut = ImageOps.fit(upright, size, Image.Resampling.LANCZOS, centering=(0.5, 0.15))
            part = target.with_suffix(".part")
            cut.save(part, "PNG")
            part.replace(target)
        return target

    @staticmethod
    def _values(given: Sequence[str] | None, default: Sequence[str], label: str) -> list[str]:
        values = [" ".join(str(value).split()) for value in (default if given is None else given)]
        values = [value for value in values if value]
        if len(values) > LIST_MAX or any(len(value) > VALUE_MAX for value in values):
            raise StepRefused(
                f"The {label} list takes {LIST_MAX} lines of at most {VALUE_MAX} characters."
            )
        return values

    def make_plan(
        self,
        character_id: str,
        *,
        made: int = DEFAULT_MADE,
        outfits: Sequence[str] | None = None,
        settings: Sequence[str] | None = None,
        seen: str = "",
        receipt: str = "",
    ) -> StepRun:
        """A new plan, or the plan ``seen`` made again with other lists. A plan with a batch in it stays as it is.

        ``receipt`` names a phone's request: the same request again finds the plan it made."""

        if made not in MADE_CHOICES:
            raise StepRefused(f"Choose one of {', '.join(map(str, MADE_CHOICES))} pictures.")
        character = self.runs.require_ready(character_id)
        old = self.newest(character_id)
        old = old if old is not None and old.rows else None
        if old is not None and receipt and old.inputs.settings.get("receipt") == receipt:
            return old
        if (old.run_id if old else "") != seen:
            raise StepRefused(_CHANGED)
        if old is not None and old.state != NOT_STARTED:
            raise StepRefused("The first batch is queued, so this plan can no longer be changed.")
        lists = {
            "outfits": self._values(outfits, OUTFITS, "outfit"),
            "settings": self._values(settings, SETTINGS, "setting"),
        }
        sources, kind = self._sources(character)
        files = [self._fitted(character_id, path) for path in sources]
        keep = made // 2
        spec = {
            "trigger": character.trigger,
            "class_word": character.class_word,
            "count": keep - keep // 5,
            "held_out": keep // 5,
            "references": [str(path) for path in files],
            "traits": _traits(character),
            "lights": LIGHTS,
            "expressions": EXPRESSIONS,
            **lists,
        }
        seed = int(hashlib.sha256(character_id.encode()).hexdigest()[:7], 16)
        try:
            plan = build_plan(spec, seed=seed)
        except PlanRefused as exc:
            raise StepRefused(f"No plan was made: {exc}.") from exc
        return self.runs.create(
            character_id,
            STEP,
            files=files,
            plan=plan,
            seeds=[item["seed"] for item in plan["items"]],
            recipe=KLEIN,
            settings={"made": made, "source": kind, "receipt": receipt, **lists},
            rows={item["id"]: {"tool": KLEIN} for item in plan["items"]},
            replacing=old.run_id if old else "",
        )

    def switch(self, character_id: str, run_id: str, row_ids: Sequence[str], off: bool) -> StepRun:
        """Leave pictures out of the plan, or take them back in. Only one that is not made and not in the queue."""

        run = self._run(character_id, run_id)
        may = {row_id for row_id, row in run.rows.items() if state_of(row) in (LEFT, FAILED, OFF)}
        if not row_ids or not set(row_ids) <= may:
            raise StepRefused("Only a picture that is not made yet can be switched on or off.")

        def change(rows: dict[str, dict[str, Any]]) -> None:
            for row_id in row_ids:
                if rows[row_id].get("job") != run.rows[row_id].get("job"):
                    raise StepRefused(_CHANGED)
                rows[row_id].pop("off", None)
                if off:
                    rows[row_id]["off"] = True

        return self.runs.change_rows(character_id, STEP, run_id, change)

    # ------------------------------------------------------------------ a batch

    def _due(self, run: StepRun, act: str) -> list[Mapping[str, Any]]:
        """The pictures of one press: ``retry``, ``missing`` or the plan's next batch (``queue``)."""

        if count(run.rows).queued:
            return []
        if act == RETRY:
            return in_state(_items(run), run.rows, FAILED)[:BATCH]
        plan, settings = run.inputs.plan, run.inputs.settings
        lists = {
            "outfits": settings["outfits"],
            "settings": settings["settings"],
            "lights": LIGHTS,
            "expressions": EXPRESSIONS,
        }
        chosen = picture_set.missing_items if act == MISSING else picture_set.next_items
        return chosen(plan, run.rows, lists, self._spec(run))

    def _spec(self, run: StepRun) -> dict[str, Any]:
        """What every prompt says about the person, in the words of the revision the plan was made from."""

        made_from = run.inputs.character_revision
        revisions = self.shelf.revisions(run.character_id)
        character = next((one for one in revisions if one.revision == made_from), revisions[-1])
        plan = run.inputs.plan
        return {
            "trigger": plan["trigger"],
            "class_word": plan["class_word"],
            "traits": _traits(character),
        }

    def prepare(
        self, character_id: str, run_id: str, row_ids: Sequence[str], act: str = NEXT
    ) -> Batch:
        """The jobs of exactly the rows the screen named; refused when those are no longer the rows to make."""

        run = self._run(character_id, run_id)
        character = self.runs.require_ready(character_id)
        if run.state == NOT_STARTED and run.inputs.character_revision != character.revision:
            raise StepRefused("The character was changed after this plan. Make the plan again.")
        if count(run.rows).queued:
            raise StepRefused("The last batch is still in the queue.")
        due = self._due(run, act)
        if not due or [item["id"] for item in due] != list(row_ids):
            raise StepRefused(_CHANGED)
        hashes = {item["reference"]["path"]: item["reference"]["sha256"] for item in due}
        for name, digest in hashes.items():
            try:
                same = sha256_file(Path(name)) == digest
            except OSError:
                same = False
            if not same:
                raise StepRefused(f"The reference picture {Path(name).name} is gone or changed.")
        records = tuple(self._record(character, run, item) for item in due)
        return Batch(character, run, tuple(due), records, act == RETRY)

    def _record(self, character: Character, run: StepRun, item: Mapping[str, Any]) -> Any:
        from src.pipeline.njr_compiler import NjrDerivation, derive_njr
        from src.pipeline.reprocess_builder import ReprocessJobBuilder

        tool = run.rows.get(item["id"], {}).get("tool") or run.inputs.recipe
        if tool not in BUILDERS:
            raise StepRefused(f"This app cannot make pictures with '{tool}'.")
        named = {"character": character.character_id, "run": run.run_id, "row": item["id"]}
        try:
            builder = ReprocessJobBuilder()  # type: ignore[no-untyped-call]  # existing unannotated constructor
            plan = builder.build_grouped_reprocess_jobs(
                items=[BUILDERS[tool](Path(item["reference"]["path"]), item["prompt"])],
                stages=["img2img"],
                pack_name="CharacterTraining",
                source="character_training",
                output_dir=self._output_dir,
                extra_metadata_builder=lambda _chunk, _folder: {"character_training": named},
            )
        except ValueError as exc:
            raise StepRefused(f"Nothing was queued: {plain(exc, 300)}") from exc
        [record] = plan.jobs
        provenance = replace(record.provenance, seed=int(item["seed"]))
        return derive_njr(record, NjrDerivation(job_id=record.job_id, provenance=provenance))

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

        self.runs.change_rows(character_id, STEP, run.run_id, reserve, start=True)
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

        self.runs.change_rows(character_id, STEP, run_id, change)

    # ------------------------------------------------------------------ results, sittings and answers

    def needs_sync(self, run: StepRun | None) -> bool:
        """Whether ``sync`` has anything to do; cheap enough for every redraw."""

        if run is None or not run.rows:
            return False
        if any(row.get("status") in _ENDED and not row.get("error") for row in run.rows.values()):
            return True
        if picture_export.due(run):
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
        if run is not None and picture_export.due(run):
            picture_export.write(self.runs, self.shelf.home(character_id), run)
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

        self.runs.change_rows(run.character_id, STEP, run.run_id, change)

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
        return f"character-pictures-{hashlib.sha256(named.encode()).hexdigest()[:12]}-b{number}"

    def _answer_file(self, task_id: str) -> Path:
        return Path(self._ratings or ".") / ANSWER_FOLDER / f"{task_id}.json"

    def _register(self, run: StepRun, number: int, scorer: Scorer | None) -> None:
        """One keep-or-reject sitting for the batch. No score is shown and none rejects a picture."""

        items = {item["id"]: item for item in _items(run)}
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

        self.runs.change_rows(run.character_id, STEP, run.run_id, change)

    def _sitting(
        self, run: StepRun, number: int, keys: Sequence[str], items: Mapping[str, Any]
    ) -> dict[str, Any]:
        character = self.shelf.latest(run.character_id)
        name = plain(character.name if character else "", 60) or "Character"
        task_id = self.task_id(run, number)

        def item(key: str) -> dict[str, Any]:
            planned = items[key]
            framing, view = FRAMING_LABELS[planned["framing"]], VIEW_LABELS[planned["bucket"]]
            picture = {"clip_id": "A", "label": "Picture", "path": run.rows[key]["file"]}
            return {"item_id": key, "title": f"{framing}, {view} view", "clips": [picture]}

        return {
            "schema": SCHEMA,
            "task_id": task_id,
            "kind": "choice",
            "title": f"{name}: training pictures, batch {number}",
            "instructions": RATE_TEXT,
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
            self.runs.change_rows(run.character_id, STEP, run.run_id, change)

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

    # ------------------------------------------------------------------ what a screen shows

    def view(self, run: StepRun | None) -> dict[str, Any]:
        """The plan and its pictures as both screens draw them. No path and no prompt."""

        if run is None or not run.rows:
            return {
                "run": "",
                "editable": True,
                "made": DEFAULT_MADE,
                "made_choices": list(MADE_CHOICES),
                "outfits": list(OUTFITS),
                "settings": list(SETTINGS),
                "lines": ["No picture plan yet. Making one queues nothing."],
                "table": [],
                "next": [],
                "off": [],
                "failed": [],
                "task": "",
            }
        settings, items = run.inputs.settings, _items(run)
        counts = count(run.rows)
        editable = run.state == NOT_STARTED
        lines = [
            f"{counts.planned - counts.off} pictures planned, to keep about {settings['made'] // 2}. "
            f"Made {counts.made}, kept {counts.kept}, rejected {counts.rejected}.",
            "Made from your approved angles."
            if settings.get("source") == "angles"
            else "Made from your reference pictures: there are no approved angles.",
            f"Tool: {TOOL_LABELS.get(run.inputs.recipe, run.inputs.recipe)}. "
            "Body pictures wear plain sports clothes.",
        ]
        if not editable:
            lines.append(
                "The lists are fixed since the first batch. Rows can still be switched off."
            )
        if self._ratings is None and (counts.sorting or counts.unrated):
            lines.append(NO_RATING)
        tasks = self.open_tasks(run)

        def named(chosen: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
            return [{"id": item["id"], "text": row_text(item)} for item in chosen]

        return {
            "run": run.run_id,
            "editable": editable,
            "made": settings["made"],
            "made_choices": list(MADE_CHOICES),
            "outfits": list(settings["outfits"]),
            "settings": list(settings["settings"]),
            "lines": lines,
            "table": table(items, run.rows),
            "next": named(self._due(run, NEXT)),
            "off": named(in_state(items, run.rows, OFF)[:OFF_SHOWN]),
            "failed": [
                {**shown, "reason": failed_words(run.rows[shown["id"]])}
                for shown in named(self._due(run, RETRY))
            ],
            "task": tasks[0] if tasks else "",
        }

    # ------------------------------------------------------------------ the kept set and its training folder

    def export(self, character_id: str, run_id: str) -> StepRun:
        """Ask for a training folder of the kept pictures; ``sync`` writes and checks it in the background."""

        return picture_export.ask(self.runs, self.require_export(character_id, run_id))

    def require_export(self, character_id: str, run_id: str) -> StepRun:
        """The run, or a refusal: only missing files and missing confirmations stop an export."""

        run = self._run(character_id, run_id)
        self.runs.require_ready(character_id)
        picture_export.require_files(run)
        return run

    def set_view(self, run: StepRun | None) -> dict[str, Any] | None:
        """What the kept set lacks and its training folders, as both screens draw them. ``None`` before any picture."""

        if run is None or not run.rows or run.state == NOT_STARTED:
            return None
        now = picture_set.picture_set(run.inputs.plan, run.rows)
        missing = self._due(run, MISSING)
        may, export_text = picture_export.offer(run, now)
        return {
            "run": run.run_id,
            "lines": [*picture_set.set_lines(now), *picture_set.steering_lines(run.rows)],
            "gaps": [
                {
                    "label": FRAMING_LABELS[gap.framing],
                    "kept": gap.kept,
                    "wanted": gap.wanted,
                    "missing": gap.missing,
                }
                for gap in now.gaps
            ],
            "missing": [{"id": item["id"], "text": row_text(item)} for item in missing],
            "missing_text": picture_set.missing_text(now, len(missing)) if missing else "",
            "export": may,
            "export_text": export_text,
            "exports": picture_export.shown(run),
        }

    def export_folder(self, run: StepRun) -> Path | None:
        """The newest training folder that passed its check."""

        return picture_export.newest_ready(self.shelf.home(run.character_id), run)


__all__ = [
    "BUILDERS",
    "DEFAULT_MADE",
    "KEEP",
    "MADE_CHOICES",
    "OUTFITS",
    "RATE_TEXT",
    "REJECT",
    "SETTINGS",
    "STEP",
    "Batch",
    "TrainingPictures",
    "plain",
]
