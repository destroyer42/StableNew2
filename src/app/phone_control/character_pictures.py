"""CHAR-TRAIN-3B1: the ``character_pictures`` section and control: the training pictures of each character.

The section holds ``TrainingPictures.view``, the same the PC's Character Training tab draws. The control makes the plan,
switches rows and queues exactly the rows the phone showed; the queued jobs are ordinary Review edits.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from src.app.character_pictures import connected, submitter, take_results
from src.app.phone_control.learning import rating_folder
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.characters.step_runs import StepRefused
from src.characters.training_pictures import TrainingPictures
from src.generation_profiles.characters import Character, CharacterShelf, hidden_in_sfw
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.pipeline.policy_warnings import SURFACE_PHONE
from src.utils import review_gateway_flags as gateway_flags

CONTROL: Final = "character_pictures"
SECTION: Final = "character_pictures"
FEATURE: Final = gateway_flags.CHARACTER_PICTURES
MAX_CHARACTERS: Final = 50


def _mode(context: ControlContext) -> Any:
    return getattr(getattr(context.app, "app_state", None), "content_visibility_mode", None)


def _pictures(context: ControlContext, shelf: CharacterShelf) -> TrainingPictures:
    folder = rating_folder(context)
    return connected(shelf, context.app, history=context.repository, rating_folder=folder)


def pictures_section(
    pictures: TrainingPictures, *, mode: Any = None, limit: int | None = None
) -> tuple[Section, list[str]]:
    """The section, and the characters whose results are due. One that does not fit is named in ``left_out``."""

    body: dict[str, Any] = {"empty": pictures.view(None), "characters": [], "left_out": []}
    due: list[str] = []
    size = len(encode_json(body))
    for character in pictures.shelf.list_latest()[:MAX_CHARACTERS]:
        character_id = character.character_id
        try:
            run = pictures.newest(character_id)
        except (ProfileStoreError, OSError):  # the characters section says it cannot be read
            continue
        if run is None or not run.rows:
            continue
        if pictures.needs_sync(run):
            due.append(character_id)
        if hidden_in_sfw(character, mode):
            continue
        shown = {"id": character_id, **pictures.view(run)}
        size += len(encode_json(shown)) + 80
        if limit is not None and size > limit:
            body["left_out"].append(character_id)
        else:
            body["characters"].append(shown)
    return Section(SECTION, body), due


def section_sources(context: ControlContext, limit: int) -> tuple[SectionSource, ...]:
    seen: list[int] = [-1]

    def build() -> tuple[Section, ...]:
        shelf = CharacterShelf()
        seen[0] = shelf.store.state.changes
        pictures = _pictures(context, shelf)
        section, due = pictures_section(pictures, mode=_mode(context), limit=limit)
        take_results(pictures, due)
        return (section,)

    def due() -> bool:
        return CharacterShelf().store.state.changes != seen[0]

    return (SectionSource(build, build_every=30.0, due=due, feature=FEATURE),)


def _texts(params: Mapping[str, Any], name: str) -> list[str]:
    value = params.get(name)
    if not isinstance(value, list | tuple) or not all(isinstance(item, str) for item in value):
        raise ActionRefused("setting_invalid")
    return list(value)


def _refused(error: Exception, detail: str = "settings_stale") -> ActionRefused:
    return ActionRefused(detail, result={"why": str(error)[:1000]})


class CharacterPicturesHandler(ControlHandler):
    """``act``: ``plan``, ``off``, ``on``, ``queue`` or ``retry``. ``run`` is the plan the phone showed, or empty."""

    def compile(
        self,
        context: ControlContext,
        request: ControlRequest,
        item: tuple[Path, str] | None,
        seeds: Callable[[], int],
    ) -> CompiledAction:
        params = request.params
        if request.settings or request.recipe is not None:
            raise ActionRefused("setting_unknown")
        shelf = CharacterShelf()
        try:
            character = shelf.latest(str(params.get("character") or ""))
        except ProfileError as error:
            raise ActionRefused("choice_unavailable") from error
        if character is None or hidden_in_sfw(character, _mode(context)):
            raise ActionRefused("choice_unavailable")
        pictures = _pictures(context, shelf)
        act, run = str(params.get("act") or ""), str(params.get("run") or "")
        try:
            if act == "plan":
                return self._plan(pictures, character, run, params)
            if act in ("off", "on"):
                return self._switch(pictures, character, run, act, _texts(params, "rows"))
            if act in ("queue", "retry"):
                return self._queue(context, pictures, character, run, act, _texts(params, "rows"))
        except (StepRefused, ProfileStoreError) as error:
            raise _refused(error) from error
        raise ActionRefused("setting_invalid")

    @staticmethod
    def _change(
        character: Character,
        identity: Sequence[str],
        lines: tuple[str, ...],
        change: Callable[[str], Any],
    ) -> CompiledAction:
        def apply(receipt_id: str) -> Mapping[str, Any]:
            try:
                return {"character": character.character_id, "run": change(receipt_id).run_id}
            except (StepRefused, ProfileStoreError) as error:
                raise _refused(error) from error

        return CompiledAction(
            (),
            (*lines, "Nothing is queued."),
            (),
            (CONTROL, character.character_id, *identity),
            reprocess=False,
            kind="followup",
            title="Training pictures",
            apply=apply,
        )

    def _plan(
        self,
        pictures: TrainingPictures,
        character: Character,
        run: str,
        params: Mapping[str, Any],
    ) -> CompiledAction:
        made = params.get("made")
        outfits, settings = _texts(params, "outfits"), _texts(params, "places")
        if type(made) is not int:
            raise ActionRefused("setting_invalid")

        def change(receipt_id: str) -> Any:
            return pictures.make_plan(
                character.character_id,
                made=made,
                outfits=outfits,
                settings=settings,
                seen=run,
                receipt=receipt_id,
            )

        lines = (
            f"{character.name}: a plan for {made} pictures",
            f"{len(outfits)} outfits, {len(settings)} settings.",
        )
        return self._change(
            character, ("plan", run, str(made), *outfits, "|", *settings), lines, change
        )

    def _switch(
        self,
        pictures: TrainingPictures,
        character: Character,
        run: str,
        act: str,
        rows: list[str],
    ) -> CompiledAction:
        def change(_receipt_id: str) -> Any:
            return pictures.switch(character.character_id, run, rows, act == "off")

        what = "left out of the plan" if act == "off" else "taken back into the plan"
        return self._change(
            character,
            (act, run, *rows),
            (f"{character.name}: {len(rows)} pictures {what}",),
            change,
        )

    def _queue(
        self,
        context: ControlContext,
        pictures: TrainingPictures,
        character: Character,
        run: str,
        act: str,
        rows: list[str],
    ) -> CompiledAction:
        batch = pictures.prepare(character.character_id, run, rows, retry=act == "retry")
        admit = submitter(context.app, surface=SURFACE_PHONE)

        def submit(records: Sequence[Any]) -> list[str]:
            pictures.queue(batch, admit, records)
            return [str(record.job_id) for record in records]

        source = pictures.view(batch.run)["lines"][1]
        return CompiledAction(
            batch.records,
            (
                f"{character.name}: {len(rows)} training pictures",
                source,
                "When they are done they come to To Rate, to keep or reject.",
            ),
            (),
            (CONTROL, character.character_id, act, run, *rows),
            reprocess=False,
            kind="followup",
            title="Training pictures",
            queue_position="last",
            submit=submit,
            result={"character": character.character_id, "run": run},
        )


HANDLER = CharacterPicturesHandler()

__all__ = [
    "CONTROL",
    "FEATURE",
    "HANDLER",
    "SECTION",
    "CharacterPicturesHandler",
    "pictures_section",
    "section_sources",
]
