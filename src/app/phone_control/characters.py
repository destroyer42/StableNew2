"""CHAR-TRAIN-2B: the characters and their training steps for the phone's ``characters`` section, and the
``character_plan`` control (CTW-1).

The PC's Character Training tab (CHAR-TRAIN-2A) reads the same ``CharacterShelf`` and ``StepRunStore``; this module only
words what they say. A gateway that does not list ``characters`` gets nothing; one that also lists
``character_coach`` gets the walkthrough of ``src.characters.coaching``, the same the PC's tab draws.

``character_plan`` saves what is trained (focus and use) as the character's next revision. Nothing here starts a job.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

from src.app.phone_control.plan import (
    ActionRefused,
    CompiledAction,
    ControlContext,
    ControlHandler,
    Section,
    SectionSource,
)
from src.app.review_gateway_protocol import ControlRequest, encode_json
from src.characters.coaching import (
    FOCUS,
    STEPS,
    TYPES,
    USES,
    Choice,
    Walk,
    plan_line,
    walkthrough,
)
from src.characters.step_runs import (
    DONE,
    FAILED,
    NOT_STARTED,
    RUNNING,
    WAITING,
    JobLookup,
    StepRunStore,
    StepView,
)
from src.generation_profiles.characters import (
    HIDDEN_NAME,
    Character,
    CharacterShelf,
    hidden_in_sfw,
    start_picture,
)
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError, RecipeChanged, RecipeGone
from src.utils import review_gateway_flags as gateway_flags

log = logging.getLogger(__name__)

#: The gateway feature the section needs.
FEATURE: Final = gateway_flags.CHARACTERS
#: The gateway feature the walkthrough and the control need.
COACH_FEATURE: Final = gateway_flags.CHARACTER_COACH
CONTROL: Final = "character_plan"
STARTS_FEATURE: Final = gateway_flags.CHARACTER_STARTS
MAX_CHARACTERS: Final = 50
_LABELS: Final[Mapping[str, str]] = {
    NOT_STARTED: "Not started",
    RUNNING: "Running",
    WAITING: "Waiting for you",
    DONE: "Done",
    FAILED: "Failed",
    "cancelled": "Cancelled",
}


def _step(view: StepView) -> dict[str, Any]:
    unavailable = view.state == NOT_STARTED and bool(view.step.unavailable)
    return {
        "id": view.step.step_id,
        "title": view.step.title,
        "state": view.state,
        "label": "Not available yet" if unavailable else _LABELS.get(view.state, view.state),
        "detail": ("" if unavailable else view.detail)[:300],
        "available": not unavailable,
        "reason": view.step.unavailable[:200] if unavailable else "",
    }


def character_state(views: Sequence[StepView]) -> str:
    """One plain line for the list."""

    states = [view.state for view in views]
    if WAITING in states:
        return "Waiting for you"
    if RUNNING in states:
        return "Running"
    if FAILED in states:
        return "Needs a look"
    if all(state == DONE for state in states):
        return "All done"
    if states and states[0] != DONE:
        return "Set up"
    for view in views:
        if view.state != DONE:
            return f"Next: {view.step.title}"[:80]
    return "Set up"


def _choices(items: Sequence[Choice]) -> list[dict[str, Any]]:
    return [
        {
            "id": item.choice_id,
            "label": item.label,
            "about": item.about,
            "later": item.later,
            "fixed": item.fixed,
        }
        for item in items
    ]


def coach_body() -> dict[str, Any]:
    """The walkthrough's words, once for all characters."""

    return {
        "steps": [
            {
                "id": step.step_id,
                "short": step.short,
                "title": step.title,
                "coach": list(step.coach),
                "advice": step.advice,
            }
            for step in STEPS
        ],
        "types": _choices(TYPES),
        "focus": _choices(FOCUS),
        "uses": _choices(USES),
    }


def walk_body(character: Character, walk: Walk) -> dict[str, Any]:
    return {
        "revision": character.revision,
        "type": character.lora_type,
        "focus": list(character.focus),
        "use": character.use,
        "place": walk.place,
        "current": walk.current,
        "next": {
            "id": walk.next.action_id,
            "label": walk.next.label[:80],
            "text": walk.next.text[:400],
            "button": walk.next.button,
        },
        "steps": [
            {
                "state": step.state,
                "label": step.label,
                "note": step.note[:400],
                "gate": [
                    {"text": line.text, "ok": line.ok, **({"blocks": True} if line.blocks else {})}
                    for line in step.gate
                ],
            }
            for step in walk.steps
        ],
    }


def characters_body(
    shelf: CharacterShelf,
    lookup: JobLookup | None = None,
    mode: Any = None,
    *,
    coached: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """The ``characters`` section body. A character that cannot be read is left out, not guessed at.

    ``coached`` adds the walkthrough. Within ``limit`` bytes the list comes first: a character whose walk does not fit
    keeps its steps and is shown as before.
    """

    runs = StepRunStore(shelf)
    found: list[dict[str, Any]] = []
    walks: list[dict[str, Any] | None] = []
    for character in shelf.list_latest()[:MAX_CHARACTERS]:
        try:
            views = runs.overview(character, lookup)
        except (ProfileStoreError, OSError) as exc:
            log.warning("characters section: %s left out: %s", character.character_id, exc)
            continue
        hidden = hidden_in_sfw(character, mode)
        found.append(
            {
                "id": character.character_id,
                "name": HIDDEN_NAME if hidden else (character.name or character.character_id)[:80],
                "done": sum(1 for view in views if view.state == DONE),
                "total": len(views),
                "state": character_state(views),
                "steps": [] if hidden else [_step(view) for view in views],
            }
        )
        walk = coached and not hidden
        walks.append(walk_body(character, walkthrough(shelf, character, views)) if walk else None)
    body: dict[str, Any] = {"characters": found}
    if not coached:
        return body
    body["coach"] = coach_body()
    size = len(encode_json(body))
    for entry, walked in zip(found, walks, strict=True):
        if walked is None:
            continue
        size += len(encode_json({"walk": walked}))
        if limit is not None and size > limit:
            break
        entry["walk"] = walked
    return body


def character_starts_section(shelf: CharacterShelf | None = None, *, mode: Any = None) -> Section:
    """REFPACK-MOTION-LIB: each character's start picture by digest; the phone finds the reviewed picture with it."""

    found = [
        {
            "id": character.character_id,
            "name": (character.name or character.character_id)[:80],
            "sha256": reference.sha256,
        }
        for character in (shelf or CharacterShelf()).list_latest()[:MAX_CHARACTERS]
        if not hidden_in_sfw(character, mode)
        and (reference := start_picture(character)) is not None
    ]
    return Section("character_starts", {"starts": found})


def _lookup(repository: Any) -> JobLookup | None:
    """Job history as the step runs read it, from the job repository the phone stack already holds."""

    read = getattr(repository, "get_job_entries", None) or getattr(
        getattr(repository, "history_store", None), "get_job_entries", None
    )
    if not callable(read):
        return None

    def lookup(job_ids: Sequence[str]) -> Mapping[str, str]:
        return {job_id: entry.status.value for job_id, entry in read(list(job_ids)).items()}

    return lookup


def characters_section(
    shelf: CharacterShelf | None = None,
    *,
    repository: Any = None,
    mode: Any = None,
    coached: bool = False,
    limit: int | None = None,
) -> Section:
    lookup = _lookup(repository)
    body = characters_body(shelf or CharacterShelf(), lookup, mode, coached=coached, limit=limit)
    return Section("characters", body)


def _mode(context: ControlContext) -> Any:
    return getattr(getattr(context.app, "app_state", None), "content_visibility_mode", None)


def section_sources(context: ControlContext, limit: int) -> tuple[SectionSource, ...]:
    """One ``characters`` section for each gateway: with the walkthrough for one that lists ``character_coach``."""

    seen: list[int] = [-1]

    def build(coached: bool) -> tuple[Section, ...]:
        shelf = CharacterShelf()
        seen[0] = shelf.store.state.changes
        return (
            characters_section(
                shelf,
                repository=context.repository,
                mode=_mode(context),
                coached=coached,
                limit=limit,
            ),
        )

    def due() -> bool:
        return CharacterShelf().store.state.changes != seen[0]

    return (
        SectionSource(
            lambda: build(False), build_every=30.0, feature=FEATURE, without=COACH_FEATURE
        ),
        SectionSource(lambda: build(True), build_every=30.0, due=due, feature=COACH_FEATURE),
    )


class CharacterPlanHandler(ControlHandler):
    """``character_plan``: what is trained for one character. The PC's step 1 saves the same fields."""

    def done_before(self, context: ControlContext, receipt_id: str) -> Mapping[str, Any] | None:
        shelf = CharacterShelf()
        for character in shelf.list_latest() if receipt_id else ():
            for revision in shelf.revisions(character.character_id):
                if revision.phone_receipt == receipt_id:
                    return self._result(revision)
        return None

    @staticmethod
    def _result(character: Character) -> dict[str, Any]:
        return {"character": character.character_id, "revision": character.revision}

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
        if params.get("revision") != character.revision:
            raise ActionRefused("settings_stale")
        focus = params.get("focus")
        if not isinstance(focus, list | tuple):
            raise ActionRefused("setting_invalid")
        try:
            wanted = replace(character, focus=tuple(focus), use=str(params.get("use")))
        except (ProfileError, TypeError) as error:
            raise ActionRefused("setting_invalid", result={"why": str(error)[:1000]}) from error
        if wanted == character:
            raise ActionRefused("no_change")

        def apply(receipt_id: str) -> Mapping[str, Any]:
            try:
                saved = shelf.save(
                    character.character_id,
                    expected_revision=character.revision,
                    focus=wanted.focus,
                    use=wanted.use,
                    phone_receipt=receipt_id,
                )
            except RecipeChanged as error:
                raise ActionRefused("settings_stale") from error
            except RecipeGone as error:
                raise ActionRefused("choice_unavailable") from error
            except (ProfileError, ProfileStoreError) as error:
                raise ActionRefused("compile_failed") from error
            return self._result(saved)

        return CompiledAction(
            (),
            (
                f"{character.name}: {plan_line(wanted)}",
                "Nothing runs. It is used by the next steps.",
            ),
            (),
            (CONTROL, character.character_id, str(character.revision), *wanted.focus, wanted.use),
            reprocess=False,
            kind="followup",
            title="What is trained",
            apply=apply,
        )


HANDLER = CharacterPlanHandler()

__all__ = [
    "COACH_FEATURE",
    "CONTROL",
    "FEATURE",
    "HANDLER",
    "MAX_CHARACTERS",
    "STARTS_FEATURE",
    "CharacterPlanHandler",
    "character_starts_section",
    "character_state",
    "characters_body",
    "characters_section",
    "coach_body",
    "section_sources",
]
