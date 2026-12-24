"""CTW-2: the ``character_reference`` section and control: a character's set-up and its reference pictures.

The section holds each character's details and, for each reference picture, what ``src.characters.reference_checks``
says of it, the same the PC's Character Training tab draws. The control starts a character, saves its details, and adds
or takes off reference pictures. Every write is one ``CharacterShelf`` revision; nothing here starts a job.

The phone names a picture by id and digest. The PC finds its own file and checks that it is a picture before any copy.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from src.app.phone_control.item_files import resolve_item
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
from src.characters.reference_checks import (
    NOT_CHECKED,
    PictureCheck,
    check_files,
    check_pictures,
    read_facts,
)
from src.generation_profiles.characters import (
    MAX_REFERENCES,
    Character,
    CharacterShelf,
    hidden_in_sfw,
)
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError, RecipeChanged, RecipeGone
from src.utils import review_gateway_flags as gateway_flags

log = logging.getLogger(__name__)

CONTROL: Final = "character_reference"
SECTION: Final = "character_reference"
FEATURE: Final = gateway_flags.CHARACTER_REFERENCE
MAX_CHARACTERS: Final = 50
#: What the phone's form holds; the PC's dialog has these and a few more.
DETAILS: Final = (
    "name",
    "trigger",
    "class_word",
    "build_phrase",
    "confirmed_adult",
    "confirmed_ai_generated",
)
_LABELS: Final[Mapping[str, str]] = {
    "name": "Name",
    "trigger": "Trigger word",
    "class_word": "Class word",
    "build_phrase": "Build phrase",
    "confirmed_adult": "Confirmed: an adult",
    "confirmed_ai_generated": "Confirmed: AI-generated",
}
_NOTHING_RUNS: Final = "Nothing runs."
#: A summary has 8 lines: the name, what is not checked and "Nothing runs" are three of them.
PICTURE_LINES: Final = 5


def _mode(context: ControlContext) -> Any:
    return getattr(getattr(context.app, "app_state", None), "content_visibility_mode", None)


def _refused(code: str, why: str) -> ActionRefused:
    return ActionRefused(code, result={"why": why[:1000]})


def _picture(sha256: str, check: PictureCheck) -> dict[str, Any]:
    return {
        "sha256": sha256,
        "ok": check.ok,
        "checks": [{"text": line.text[:200], "ok": line.ok} for line in check.lines],
    }


def reference_section(
    shelf: CharacterShelf, *, mode: Any = None, limit: int | None = None
) -> Section:
    """The section. A character that does not fit within ``limit`` bytes is named in ``left_out``."""

    body: dict[str, Any] = {
        "characters": [],
        "left_out": [],
        "max_pictures": MAX_REFERENCES,
        "not_checked": NOT_CHECKED,
    }
    size = len(encode_json(body))
    for character in shelf.list_latest()[:MAX_CHARACTERS]:
        if hidden_in_sfw(character, mode):
            continue
        checks = check_files(
            shelf.reference_path(character.character_id, item) for item in character.references
        )
        shown = {
            "id": character.character_id,
            "revision": character.revision,
            **{key: getattr(character, key) for key in DETAILS},
            "pictures": [
                _picture(item.sha256, check)
                for item, check in zip(character.references, checks, strict=True)
            ],
        }
        size += len(encode_json(shown)) + 80
        if limit is not None and size > limit:
            body["left_out"].append(character.character_id)
        else:
            body["characters"].append(shown)
    return Section(SECTION, body)


def _value(value: Any) -> str:
    return ("yes" if value else "no") if isinstance(value, bool) else (str(value)[:150] or "none")


def _shown(good: Sequence[str], look: Sequence[str]) -> list[str]:
    """One line for each picture while they fit in a summary; else the warnings, and the rest counted."""

    if len(good) + len(look) <= PICTURE_LINES:
        return [*look, *good]
    lines = list(look)
    room = PICTURE_LINES - bool(good)
    if len(lines) > room:
        lines = [*lines[: room - 1], f"{len(lines) - room + 1} more pictures have a warning."]
    if good:
        lines.append(f"{len(good)} pictures passed: opened, right format, large enough.")
    return lines


class CharacterReferenceHandler(ControlHandler):
    """``character_reference``: ``create``, ``details``, ``add`` and ``remove``."""

    def section_sources(self, context: ControlContext) -> tuple[SectionSource, ...]:
        seen: list[int] = [-1]

        def build() -> tuple[Section, ...]:
            shelf = CharacterShelf()
            seen[0] = shelf.store.state.changes
            return (reference_section(shelf, mode=_mode(context), limit=MAX_SECTION_BYTES),)

        def due() -> bool:
            return CharacterShelf().store.state.changes != seen[0]

        return (SectionSource(build, build_every=30.0, due=due, feature=FEATURE),)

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
        act = str(params.get("act") or "")
        if act == "create":
            return self._create(shelf, params)
        try:
            character = shelf.latest(str(params.get("character") or ""))
        except ProfileError as error:
            raise ActionRefused("choice_unavailable") from error
        if character is None or hidden_in_sfw(character, _mode(context)):
            raise ActionRefused("choice_unavailable")
        if params.get("revision") != character.revision:
            raise ActionRefused("settings_stale")
        if act == "details":
            return self._details(shelf, character, params)
        if act == "add":
            return self._add(context, shelf, character, params)
        if act == "remove":
            return self._remove(shelf, character, params)
        raise ActionRefused("setting_unknown")

    # ------------------------------------------------------------------ the four acts

    def _create(self, shelf: CharacterShelf, params: Mapping[str, Any]) -> CompiledAction:
        values = {key: params[key] for key in DETAILS if key in params}
        try:
            wanted = Character("char-new", 1, **values)
        except (ProfileError, TypeError) as error:
            raise _refused("setting_invalid", str(error)) from error

        def require_new() -> None:
            # Two requests to start the same character make one: the second finds the first by its name.
            taken = wanted.name.casefold()
            if any(one.name.casefold() == taken for one in shelf.list_latest()):
                why = f"There is already a character called {wanted.name}. Choose another name."
                raise _refused("setting_invalid", why)

        def write(receipt_id: str) -> Character:
            require_new()
            return shelf.create(**values, phone_receipt=receipt_id)

        require_new()
        lines = [f"{_LABELS[key]}: {_value(getattr(wanted, key))}" for key in DETAILS]
        identity = ("create", *(str(getattr(wanted, key)) for key in DETAILS))
        return self._action("New character", lines, identity, write)

    def _details(
        self, shelf: CharacterShelf, character: Character, params: Mapping[str, Any]
    ) -> CompiledAction:
        values = {key: params[key] for key in DETAILS if key in params}
        try:
            data = {**{key: getattr(character, key) for key in DETAILS}, **values}
            wanted = Character(character.character_id, character.revision, **data)
        except (ProfileError, TypeError) as error:
            raise _refused("setting_invalid", str(error)) from error
        changed = [key for key in DETAILS if getattr(wanted, key) != getattr(character, key)]
        if not changed:
            raise ActionRefused("no_change")
        new = {key: getattr(wanted, key) for key in changed}
        lines = [f"{_LABELS[key]}: {_value(new[key])}" for key in changed]
        identity = ("details", *(f"{key}={new[key]}" for key in changed))
        return self._save("The character", shelf, character, lines, identity, new)

    def _add(
        self,
        context: ControlContext,
        shelf: CharacterShelf,
        character: Character,
        params: Mapping[str, Any],
    ) -> CompiledAction:
        named = params.get("pictures")
        if not isinstance(named, list | tuple) or not named:
            raise ActionRefused("setting_invalid")
        if context.ledger is None or context.output_root is None:
            raise ActionRefused("choice_unavailable")
        root = Path(context.output_root)
        paths, digests = [], []
        for entry in named:
            path, digest = resolve_item(
                context.ledger, root, str(entry.get("library_id")), str(entry.get("sha256"))
            )
            paths.append(path)
            digests.append(digest)
        listed = {item.sha256 for item in character.references}
        # A listed picture whose copy is gone can be added again: that puts the file back.
        there = {
            item.sha256
            for item in character.references
            if shelf.reference_path(character.character_id, item).is_file()
        }
        good: list[str] = []
        look: list[str] = []
        wanted: dict[str, Path] = {}
        checks = check_pictures([read_facts(path) for path in paths])
        for number, (path, digest, check) in enumerate(
            zip(paths, digests, checks, strict=True), start=1
        ):
            if digest in there:
                look.append(f"Picture {number}: already a reference picture. It is not added.")
                continue
            try:
                shelf.read_picture(path)
            except ProfileStoreError as error:
                why = f"Picture {number} cannot be used. {check.summary} Nothing was added."
                raise _refused("setting_invalid", why) from error
            (good if check.ok else look).append(f"Picture {number}: {check.summary}")
            wanted.setdefault(digest, path)
        if not wanted:
            why = "Already a reference picture of this character. Nothing was added."
            raise _refused("no_change", why)
        have, new = len(listed), len(wanted.keys() - listed)
        if have + new > MAX_REFERENCES:
            why = f"A character keeps at most {MAX_REFERENCES} reference pictures; this one has {have}."
            raise _refused("setting_invalid", f"{why} Nothing was added.")
        lines = [*_shown(good, look), NOT_CHECKED]
        identity = ("add", *wanted)
        pictures = tuple(wanted.values())
        return self._save(
            "Reference pictures", shelf, character, lines, identity, {}, pictures=pictures
        )

    def _remove(
        self, shelf: CharacterShelf, character: Character, params: Mapping[str, Any]
    ) -> CompiledAction:
        digest = str(params.get("reference") or "")
        left = tuple(item for item in character.references if item.sha256 != digest)
        if len(left) == len(character.references):
            raise ActionRefused("choice_unavailable")
        number = [item.sha256 for item in character.references].index(digest) + 1
        lines = [f"Reference picture {number} is taken off. The file is not deleted."]
        if number == 1 and left:
            lines.append("The next picture becomes the start picture.")
        identity = ("remove", digest)
        values = {"references": left}
        return self._save("Reference pictures", shelf, character, lines, identity, values)

    # ------------------------------------------------------------------ writing

    def _save(
        self,
        title: str,
        shelf: CharacterShelf,
        character: Character,
        lines: Sequence[str],
        identity: Sequence[str],
        values: Mapping[str, Any],
        *,
        pictures: Sequence[Path] = (),
    ) -> CompiledAction:
        def write(receipt_id: str) -> Character:
            return shelf.save(
                character.character_id,
                expected_revision=character.revision,
                pictures=pictures,
                phone_receipt=receipt_id,
                **values,
            )

        about = (character.character_id, str(character.revision), *identity)
        return self._action(title, [character.name, *lines], about, write)

    def _action(
        self,
        title: str,
        lines: Sequence[str],
        identity: Sequence[str],
        write: Callable[[str], Character],
    ) -> CompiledAction:
        def apply(receipt_id: str) -> Mapping[str, Any]:
            if done := self.done_before(ControlContext(), receipt_id):
                return done
            try:
                return self._result(write(receipt_id))
            except RecipeChanged as error:
                raise ActionRefused("settings_stale") from error
            except RecipeGone as error:
                raise ActionRefused("choice_unavailable") from error
            except (ProfileError, ProfileStoreError) as error:
                log.warning("character_reference: nothing was written: %s", error)
                raise ActionRefused("compile_failed") from error

        return CompiledAction(
            (),
            (*lines, _NOTHING_RUNS),
            (),
            (CONTROL, *identity),
            reprocess=False,
            kind="followup",
            title=title,
            apply=apply,
        )


HANDLER = CharacterReferenceHandler()

__all__ = [
    "CONTROL",
    "FEATURE",
    "HANDLER",
    "SECTION",
    "CharacterReferenceHandler",
    "reference_section",
]
