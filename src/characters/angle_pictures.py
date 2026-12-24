"""Make and rate the angle pictures of a character (CTW-3), and keep the approved ones as the character's views.

One tap queues the whole set as ordinary Review edit jobs. A new set is worked out in memory first (``prepare``) and is
written only when it is queued, under the id the screen's request was made for; when another screen was first, nothing is
queued. Queueing, results, sittings and answers are ``PictureStep``'s, as for the training pictures.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from src.characters import angle_rows
from src.characters.angle_rows import BY_ID, GONE, MAKE, RATE, REFERENCE, RETRY, STEP, Action
from src.characters.dataset.plan import traits_words
from src.characters.picture_jobs import edit_job
from src.characters.picture_rows import FAILED as ROW_FAILED
from src.characters.picture_rows import TOOL_LABELS, count, failed_words, state_of
from src.characters.picture_step import CHANGED, NO_RATING, Batch, PictureStep, Submit
from src.characters.step_runs import NOT_STARTED, StepInputs, StepRefused, StepRun
from src.generation_profiles.characters import (
    Character,
    CharacterView,
    sha256_file,
    start_picture,
)
from src.generation_profiles.store import ProfileStoreError

log = logging.getLogger(__name__)
RATE_TEXT = (
    "Keep only a picture where you would say 'same person' at once, and where the head is turned as its title says. "
    "Left and right are as you see them in the picture. Reject a nice picture of a different face."
)


class AnglePictures(PictureStep):
    step = STEP
    task_prefix = "character-angles"
    sitting_name = "angle pictures"
    rate_text = RATE_TEXT

    def item_title(self, item: Mapping[str, Any]) -> str:
        return BY_ID[item["angle"]].label

    # ------------------------------------------------------------------ what is asked for

    def _item(
        self, character: Character, run_id: str, row_id: str, reference: Mapping[str, str]
    ) -> dict[str, Any]:
        angle = BY_ID[angle_rows.angle_of(row_id)]
        traits = [t for t in (*character.traits, character.build_phrase) if t.strip()]
        named = f"{character.character_id}/{run_id}/{row_id}"
        return {
            "id": row_id,
            "angle": angle.angle_id,
            "bucket": angle.bucket,
            "seed": int(hashlib.sha256(named.encode()).hexdigest()[:7], 16),
            "prompt": (
                f"Photo of the same adult {character.class_word} as in the reference picture, with "
                f"{traits_words(traits)}. Head and shoulders portrait, {angle.words}, a neutral expression, the same "
                "hair and clothes, a plain light grey background, soft even light."
            ),
            "reference": dict(reference),
        }

    def _new_set(self, character: Character, old: StepRun | None, chosen: Action) -> StepRun:
        """The set as it will be written; nothing is written here but a cut copy of the front picture."""

        front = start_picture(character)
        if front is None:
            raise StepRefused("Add a front picture of the character first.")
        cid = character.character_id
        source = self._fitted(cid, self.shelf.reference_path(cid, front))
        reference = {"path": str(source), "sha256": sha256_file(source)}
        waits = old is not None and old.state == NOT_STARTED
        run_id = old.run_id if old is not None and waits else self.runs.next_id(cid, STEP)
        made = [self._item(character, run_id, key, reference) for key in chosen.rows]
        inputs = StepInputs(
            character.revision,
            plan={"items": made},
            seeds=tuple(item["seed"] for item in made),
            recipe=chosen.editor,
            settings={"front": front.sha256},
        )
        rows = {key: {"tool": chosen.editor} for key in chosen.rows}
        return StepRun(cid, STEP, run_id, inputs, rows=rows)

    def prepare(
        self,
        character_id: str,
        run_id: str,
        act: str,
        row_ids: Sequence[str],
        *,
        angle: str = "",
        editor: str = "",
    ) -> Batch:
        """The jobs of one button exactly as the screen showed it; refused when that button is no longer offered."""

        character = self.runs.require_ready(character_id)
        run = self.newest(character_id)
        run = run if run is not None and run.rows else None
        if (run.run_id if run else "") != run_id or act == REFERENCE:
            raise StepRefused(CHANGED)
        asked = (act, tuple(row_ids), angle, editor)
        chosen = next(
            (
                one
                for one in angle_rows.actions(run, character)
                if (one.act, one.rows, one.angle, one.editor) == asked
            ),
            None,
        )
        if chosen is None:
            raise StepRefused(CHANGED)
        if chosen.act == MAKE or run is None:
            run = self._new_set(character, run, chosen)
        known = angle_rows.items(run)
        first = next(iter(known.values()))
        due = [
            known.get(key) or self._item(character, run.run_id, key, first["reference"])
            for key in chosen.rows
        ]
        self._check_sources(due)
        records = tuple(edit_job(character, run, item, self._output_dir) for item in due)
        return Batch(character, run, tuple(due), records, chosen.act == RETRY)

    def queue(self, batch: Batch, submit: Submit, records: Sequence[Any] | None = None) -> StepRun:
        """As every step; a new set is written first. The store refuses it when its id was taken meanwhile."""

        run = batch.run
        if not run.created_at:
            taken = self.newest(run.character_id)
            replacing = taken is not None and taken.run_id == run.run_id
            inputs = run.inputs
            written = self.runs.create(
                run.character_id,
                STEP,
                files=sorted({item["reference"]["path"] for item in batch.items}),
                plan=inputs.plan,
                seeds=inputs.seeds,
                recipe=inputs.recipe,
                settings=inputs.settings,
                rows=run.rows,
                replacing=run.run_id if replacing else "",
                expect=run.run_id,
            )
            batch = replace(batch, run=written)
        return super().queue(batch, submit, records)

    # ------------------------------------------------------------------ the approved ones are the character's views

    def _more_to_do(self, run: StepRun) -> bool:
        return any(angle_rows.is_kept(row) and not row.get("stored") for row in run.rows.values())

    def _finish(self, run: StepRun) -> None:
        """Copy the kept pictures and write them in the record. A record changed meanwhile is tried at the next look."""

        character = self.shelf.latest(run.character_id)
        if character is None:
            return
        known = angle_rows.items(run)
        front = str(run.inputs.settings.get("front", ""))
        views: list[CharacterView] = []
        marks: dict[str, Any] = {}
        try:
            for key, row in run.rows.items():
                if not angle_rows.is_kept(row):
                    continue
                angle = known[key]["angle"]
                view = next(
                    (
                        one
                        for one in character.views
                        if one.sha256 == row["sha256"] and one.step_run == run.run_id
                    ),
                    None,
                )
                if view is None:
                    view = self.shelf.keep_view(
                        run.character_id, Path(row["file"]), row["sha256"], angle, front, run.run_id
                    )
                if view is None:
                    log.warning("An approved angle picture is gone or changed and is not kept")
                    marks[key] = GONE
                    continue
                marks[key] = True
                if all(one.sha256 != view.sha256 for one in views):
                    views.append(view)
            if views and tuple(views) != character.views:
                self.shelf.save(
                    run.character_id, expected_revision=character.revision, views=tuple(views)
                )
        except ProfileStoreError as error:
            log.warning("The approved angles are not in the record yet (%s)", type(error).__name__)
            return

        def change(rows: dict[str, dict[str, Any]]) -> None:
            for key, mark in marks.items():
                rows[key]["stored"] = mark

        self.runs.change_rows(run.character_id, STEP, run.run_id, change)

    def answer(
        self, character_id: str, task_id: str, answers: Mapping[str, tuple[str, str]]
    ) -> None:
        super().answer(character_id, task_id, answers)
        run = self.newest(character_id)
        if run is not None and self._more_to_do(run):
            self._finish(run)

    # ------------------------------------------------------------------ what a screen shows

    def view(self, run: StepRun | None, character: Character) -> dict[str, Any]:
        """The angles and the buttons as both screens draw them. No path and no prompt."""

        run = run if run is not None and run.rows else None
        offered = [one.shown() for one in angle_rows.actions(run, character)]
        if run is None:
            lines = ["No angle pictures yet."]
            return {"run": "", "lines": lines, "table": [], "actions": offered, "task": ""}
        counts = count(run.rows)
        lines = [
            f"Made {counts.made} of {counts.planned}, kept {counts.kept}, rejected {counts.rejected}.",
            f"Tool: {TOOL_LABELS.get(run.inputs.recipe, run.inputs.recipe)}.",
        ]
        if counts.queued:
            lines.append(f"{counts.queued} pictures are in the queue.")
        elif counts.sorting:
            lines.append("The new pictures are being put in To Rate.")
        if angle_rows.new_front(run, character):
            lines.append("These angles were made from an earlier front picture.")
        gone = sum(row.get("stored") == GONE for row in run.rows.values())
        if gone:
            lines.append(f"{gone} approved pictures are gone from the PC and do not count.")
        said = {failed_words(row) for row in run.rows.values() if state_of(row) == ROW_FAILED}
        lines.extend(sorted(said)[:3])
        if run.reason and counts.sorting and not counts.queued:
            lines.append(run.reason)
        if self._ratings is None and (counts.sorting or counts.unrated):
            lines.append(NO_RATING)
        tasks = self.open_tasks(run)
        if tasks:
            text = "Keep or reject each picture."
            offered.insert(0, Action(RATE, "Rate the angle pictures", text).shown())
        return {
            "run": run.run_id,
            "lines": list(dict.fromkeys(lines)),
            "table": angle_rows.table(run),
            "actions": offered,
            "task": tasks[0] if tasks else "",
        }


__all__ = ["RATE_TEXT", "STEP", "AnglePictures"]
