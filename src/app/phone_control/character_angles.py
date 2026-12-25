"""CTW-3: the ``character_angles`` section and control: the angle pictures of each character.

The section holds ``AnglePictures.view``, the same the PC's Character Training tab draws. The control queues exactly the
button the phone showed; the queued jobs are ordinary Review edits. The phone names a button, never a file.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from src.app.character_pictures import connected_angles, submitter, take_results
from src.app.phone_control.learning import rating_folder
from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.phone_control.sections_recipes import MAX_SECTION_BYTES
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.characters.angle_pictures import AnglePictures
from src.characters.step_runs import StepRefused
from src.generation_profiles.characters import CharacterShelf, hidden_in_sfw, setup_missing
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.pipeline.policy_warnings import SURFACE_PHONE
from src.utils import review_gateway_flags as gateway_flags

CONTROL: Final = "character_angles"
SECTION: Final = "character_angles"
FEATURE: Final = gateway_flags.CHARACTER_ANGLES
MAX_CHARACTERS: Final = 50


def _mode(context: ControlContext) -> Any:
    return getattr(getattr(context.app, "app_state", None), "content_visibility_mode", None)


def _angles(context: ControlContext, shelf: CharacterShelf) -> AnglePictures:
    folder = rating_folder(context)
    return connected_angles(shelf, context.app, history=context.repository, rating_folder=folder)


def angles_section(
    angles: AnglePictures, *, mode: Any = None, limit: int = MAX_SECTION_BYTES
) -> tuple[Section, list[str]]:
    """The section, and the characters whose results are due. One whose set-up is not finished is not listed."""

    body: dict[str, Any] = {"characters": [], "left_out": []}
    due: list[str] = []
    size = len(encode_json(body))
    for character in angles.shelf.list_latest()[:MAX_CHARACTERS]:
        character_id = character.character_id
        try:
            run = angles.newest(character_id)
        except (ProfileStoreError, OSError):  # the characters section says it cannot be read
            continue
        if angles.needs_sync(run):
            due.append(character_id)
        if hidden_in_sfw(character, mode) or setup_missing(character):
            continue
        shown = {"id": character_id, **angles.view(run, character)}
        size += len(encode_json(shown)) + 80
        body["left_out" if size > limit else "characters"].append(
            character_id if size > limit else shown
        )
    return Section(SECTION, body), due


def _refused(error: Exception) -> ActionRefused:
    return ActionRefused("settings_stale", result={"why": str(error)[:1000]})


class CharacterAnglesHandler(ControlHandler):
    """``act``, ``angle``, ``editor`` and ``rows`` are the button as shown; ``run`` is the set shown, or empty."""

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        seen: list[int] = [-1]

        def build() -> tuple[Section, ...]:
            shelf = CharacterShelf()
            seen[0] = shelf.store.state.changes
            angles = _angles(context, shelf)
            section, due = angles_section(angles, mode=_mode(context))
            take_results(angles, due)
            return (section,)

        def changed() -> bool:
            return CharacterShelf().store.state.changes != seen[0]

        return (SectionSource(build, build_every=30.0, due=changed, feature=FEATURE),)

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
        rows = params.get("rows")
        if not isinstance(rows, list | tuple) or not all(isinstance(row, str) for row in rows):
            raise ActionRefused("setting_invalid")
        act, run, angle, editor = (
            str(params.get(name) or "") for name in ("act", "run", "angle", "editor")
        )
        angles = _angles(context, shelf)
        try:
            batch = angles.prepare(
                character.character_id, run, act, rows, angle=angle, editor=editor
            )
        except (StepRefused, ProfileStoreError) as error:
            raise _refused(error) from error
        admit = submitter(context.app, surface=SURFACE_PHONE)

        def submit(records: Sequence[Any]) -> list[str]:
            angles.queue(batch, admit, records)
            return [str(record.job_id) for record in records]

        return CompiledAction(
            batch.records,
            (
                f"{character.name}: {len(rows)} angle pictures",
                "Made from the front picture.",
                "When they are done they come to To Rate, to keep or reject.",
            ),
            (),
            (CONTROL, character.character_id, act, run, angle, editor, *rows),
            reprocess=False,
            kind="followup",
            title="Angle pictures",
            queue_position="last",
            submit=submit,
            result={"character": character.character_id, "run": batch.run.run_id},
        )


HANDLER = CharacterAnglesHandler()

__all__ = ["CONTROL", "FEATURE", "HANDLER", "SECTION", "CharacterAnglesHandler", "angles_section"]
