"""Make and rate the training pictures of a character (CHAR-TRAIN-3B1): the plan, the batches and the answers.

CHAR-TRAIN-3B2 adds what the kept set lacks, the pictures that fill it, and the training folder (``picture_export``).

The Character Training tab and the phone's Characters page both use ``TrainingPictures`` and draw its ``view``, so they
show the same state in the same words. Nothing here needs a window, a gateway or a GPU: a batch is a list of ordinary
Review edit jobs, which the caller's ``submit`` hands to ``JobService``.

Queueing, results, sittings and answers are ``PictureStep``'s (``picture_step``), which the angle pictures use too.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.characters import picture_export, picture_set
from src.characters.dataset.faces import MAX_REFERENCES
from src.characters.dataset.plan import PlanRefused, build_plan
from src.characters.picture_jobs import EXPRESSIONS, LIGHTS, OUTFITS, SETTINGS, edit_job, plain
from src.characters.picture_rows import (
    BATCH,
    FAILED,
    FRAMING_LABELS,
    KLEIN,
    LEFT,
    OFF,
    TOOL_LABELS,
    VIEW_LABELS,
    count,
    failed_words,
    in_state,
    items_of,
    row_text,
    state_of,
    table,
)
from src.characters.picture_step import (
    CHANGED,
    KEEP,
    NO_RATING,
    READ_ERRORS,
    REJECT,
    Batch,
    PictureStep,
    Scorer,
)
from src.characters.step_runs import DONE as RUN_DONE
from src.characters.step_runs import NOT_STARTED, StepRefused, StepRun
from src.generation_profiles.characters import Character

STEP = "training_stills"
MADE_CHOICES = (50, 100, 150)
DEFAULT_MADE = 100
VALUE_MAX = 120
LIST_MAX = 20
OFF_SHOWN = 50
NEXT, RETRY, MISSING = "queue", "retry", "missing"

RATE_TEXT = (
    "Keep: clearly the same person, sharp, the right number of fingers. Reject when in doubt. "
    "Look twice at close-ups and full-body pictures: the edit tool often misses a change of distance, so check that "
    "the picture is what its title says."
)


def _traits(character: Character) -> list[str]:
    return [t for t in (*character.traits, character.build_phrase) if t.strip()]


def _items(run: StepRun) -> list[Mapping[str, Any]]:
    return items_of(run.inputs.plan["items"], run.rows)


class TrainingPictures(PictureStep):
    step = STEP
    task_prefix = "character-pictures"
    sitting_name = "training pictures"
    rate_text = RATE_TEXT

    def item_title(self, item: Mapping[str, Any]) -> str:
        return f"{FRAMING_LABELS[item['framing']]}, {VIEW_LABELS[item['bucket']]} view"

    def _more_to_do(self, run: StepRun) -> bool:
        return picture_export.due(run)

    def _finish(self, run: StepRun) -> None:
        picture_export.write(self.runs, self.shelf.home(run.character_id), run)

    # ------------------------------------------------------------------ the plan

    def _sources(self, character: Character) -> tuple[list[Path], str]:
        """The approved angles when there are any, else the reference pictures."""

        home = self.shelf.home(character.character_id)
        first: dict[str, Path] = {}
        more = []
        for view in character.views:  # one of every angle before a second of any
            path = self.shelf.view_path(character.character_id, view)
            if path.is_file():
                if first.setdefault(view.angle, path) != path:
                    more.append(path)
        if first:
            return [*first.values(), *more][:MAX_REFERENCES], "angles"
        for run in reversed(self.runs.runs(character.character_id, "reference_sheet")):
            found = [home / name for name in run.outputs] if run.state == RUN_DONE else []
            found = [path for path in found if path.is_file()]
            if found:
                return found[:MAX_REFERENCES], "angles"
        paths = [self.shelf.reference_path(character.character_id, r) for r in character.references]
        return paths[:MAX_REFERENCES], "references"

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
            raise StepRefused(CHANGED)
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
                    raise StepRefused(CHANGED)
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
            raise StepRefused(CHANGED)
        self._check_sources(due)
        records = tuple(edit_job(character, run, item, self._output_dir) for item in due)
        return Batch(character, run, tuple(due), records, act == RETRY)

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
    "DEFAULT_MADE",
    "KEEP",
    "MADE_CHOICES",
    "OUTFITS",
    "READ_ERRORS",
    "RATE_TEXT",
    "REJECT",
    "SETTINGS",
    "STEP",
    "Batch",
    "Scorer",
    "TrainingPictures",
    "plain",
]
