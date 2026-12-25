"""Characters beside the Custom generation profiles and the clip recipes (CHAR-TRAIN-2A, the first part of CHAR-LIB CL-1).

One more kind in the same per-user directory, kept by the same rules: a revision is immutable once written, a save names
the revision it read, and an archived character waits with every revision until it is restored::

    profiles/character/<id>/r0001.json     one immutable file per revision
    characters/<id>/refs/<sha16>.png       the character's own copies of its approved reference pictures
    characters/<id>/views/<sha16>.png      its approved angles
    characters/<id>/steps/...              its step runs (``src.characters.step_runs``)

Characters are AI-generated adults only. ``setup_missing`` says what still keeps a character in its set-up step; the two
confirmations are always part of it. Nothing here deletes a picture: one taken off the record stays in the folder.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

from PIL import Image

from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import (
    GenerationProfileStore,
    ProfileStoreError,
    RecipeChanged,
    RecipeGone,
)
from src.state.content_visibility import ContentVisibilityMode, normalize_content_visibility_mode
from src.utils.atomic_io import atomic_publish_bytes, atomic_publish_json
from src.utils.picker_order import picker_key

SCHEMA_VERSION = 1
KIND_CHARACTER = "character"
NAME_MAX = 60
TEXT_MAX = 2000
MAX_REFERENCES = 8
CLASS_WORDS = ("woman", "man")
CONTENT_RATINGS = ("adult", "sfw")
LORA_KINDS = ("stills", "video")
#: What a LoRA teaches. Only ``character`` can be chosen; the others are kept for later packages.
LORA_TYPES = ("character", "face_only", "outfit", "setting", "style")
LORA_TYPES_READY = ("character",)
#: The parts of a character the training pictures weigh. The face always counts.
FOCUS_PARTS = ("face", "body", "hands", "anatomy")
DEFAULT_FOCUS = ("face", "body")
_SUFFIXES = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_TRIGGER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,39}$")
_REVISION_RE = re.compile(r"^r(\d{4,})\.json$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_FILE_RE = re.compile(r"^[0-9a-f]{16}\.(png|jpg|webp)$")


def sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _text(value: Any, label: str, maximum: int = TEXT_MAX) -> str:
    if not isinstance(value, str) or len(value.strip()) > maximum:
        raise ProfileError(f"{label} must be text of at most {maximum} characters")
    return value.strip()


@dataclass(frozen=True)
class CharacterReference:
    """One approved picture: a copy in the character's own folder, named by its content."""

    file: str
    sha256: str
    note: str = ""

    def __post_init__(self) -> None:
        if not _SHA_RE.match(str(self.sha256)) or not _FILE_RE.match(str(self.file)):
            raise ProfileError("a reference picture needs its content name and SHA-256")
        if not self.file.startswith(self.sha256[:16]):
            raise ProfileError("a reference picture's name and SHA-256 disagree")
        object.__setattr__(self, "note", _text(self.note, "the picture's note"))


@dataclass(frozen=True)
class CharacterView:
    """One approved angle (CTW-3): a copy in the character's own folder, and what it was made from."""

    angle: str
    file: str
    sha256: str
    #: The SHA-256 of the reference picture it was made from, and the step run that made it.
    reference: str = ""
    step_run: str = ""

    def __post_init__(self) -> None:
        if not _ID_RE.match(str(self.angle)):
            raise ProfileError("a view needs the name of its angle")
        if not _SHA_RE.match(str(self.sha256)) or not _FILE_RE.match(str(self.file)):
            raise ProfileError("a view needs its content name and SHA-256")
        if not self.file.startswith(self.sha256[:16]):
            raise ProfileError("a view's name and SHA-256 disagree")


@dataclass(frozen=True)
class CharacterLora:
    """One registered LoRA and the step run that made it."""

    kind: str
    file: str
    sha256: str
    strength: float
    step_run: str = ""

    def __post_init__(self) -> None:
        if self.kind not in LORA_KINDS:
            raise ProfileError(f"a LoRA is one of {', '.join(LORA_KINDS)}")
        if not self.file or not _SHA_RE.match(str(self.sha256)):
            raise ProfileError("a LoRA needs its file and SHA-256")
        if isinstance(self.strength, bool) or not isinstance(self.strength, (int, float)):
            raise ProfileError("a LoRA's strength must be a number")


@dataclass(frozen=True)
class Character:
    """One immutable revision of a character."""

    character_id: str
    revision: int
    name: str
    content: str = "adult"
    trigger: str = ""
    class_word: str = ""
    traits: tuple[str, ...] = ()
    build_phrase: str = ""
    confirmed_adult: bool = False
    confirmed_ai_generated: bool = False
    references: tuple[CharacterReference, ...] = ()
    loras: tuple[CharacterLora, ...] = ()
    notes: str = ""
    #: What is trained (CTW-1). A record without these reads as a character, face and body, for pictures.
    lora_type: str = "character"
    focus: tuple[str, ...] = DEFAULT_FOCUS
    use: str = "stills"
    #: The approved angles (CTW-3). A record without any reads as before.
    views: tuple[CharacterView, ...] = ()
    #: The phone request that wrote this revision, so the same request is never carried out twice.
    phone_receipt: str = ""
    created_at: str = ""
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != SCHEMA_VERSION:
            raise ProfileError(f"unsupported character schema {self.schema_version}")
        if not isinstance(self.character_id, str) or not _ID_RE.match(self.character_id):
            raise ProfileError("a character id must be a plain token")
        if type(self.revision) is not int or self.revision < 1:
            raise ProfileError("revision must be a positive whole number")
        name = _text(self.name, "the name", NAME_MAX)
        if not name:
            raise ProfileError("a character needs a name")
        if self.content not in CONTENT_RATINGS:
            raise ProfileError(f"content is one of {', '.join(CONTENT_RATINGS)}")
        trigger = _text(self.trigger, "the trigger word")
        if trigger and not _TRIGGER_RE.match(trigger):
            raise ProfileError(
                "the trigger word is 2 to 40 letters, digits, hyphens or underscores, without spaces"
            )
        if self.class_word and self.class_word not in CLASS_WORDS:
            raise ProfileError(f"the class word is one of {', '.join(CLASS_WORDS)}")
        if type(self.confirmed_adult) is not bool or type(self.confirmed_ai_generated) is not bool:
            raise ProfileError("a confirmation is yes or no")
        if isinstance(self.traits, str):
            raise ProfileError("traits must be a list")
        traits = tuple(text for item in self.traits if (text := _text(item, "a trait")))
        if len(self.references) > MAX_REFERENCES:
            raise ProfileError(f"a character keeps at most {MAX_REFERENCES} reference pictures")
        if len({item.sha256 for item in self.references}) != len(self.references):
            raise ProfileError("the same reference picture is listed twice")
        if self.lora_type not in LORA_TYPES_READY:
            later = self.lora_type in LORA_TYPES
            raise ProfileError(
                "this type comes later; choose one character"
                if later
                else f"the type is one of {', '.join(LORA_TYPES)}"
            )
        if self.use not in LORA_KINDS:
            raise ProfileError(f"the use is one of {', '.join(LORA_KINDS)}")
        if isinstance(self.focus, str) or any(part not in FOCUS_PARTS for part in self.focus):
            raise ProfileError(f"the focus is a list of {', '.join(FOCUS_PARTS)}")
        if "face" not in self.focus:
            raise ProfileError("the face is always part of the focus")
        focus = tuple(part for part in FOCUS_PARTS if part in self.focus)
        object.__setattr__(self, "focus", focus)
        object.__setattr__(self, "phone_receipt", _text(self.phone_receipt, "the receipt", 100))
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "trigger", trigger)
        object.__setattr__(self, "traits", traits)
        object.__setattr__(self, "build_phrase", _text(self.build_phrase, "the build phrase"))
        object.__setattr__(self, "notes", _text(self.notes, "the notes"))
        object.__setattr__(self, "references", tuple(self.references))
        object.__setattr__(self, "loras", tuple(self.loras))
        object.__setattr__(self, "views", tuple(self.views))

    def to_dict(self) -> dict[str, Any]:
        return {"kind": KIND_CHARACTER, **asdict(self)}

    @classmethod
    def from_dict(cls, data: Any) -> Character:
        if not isinstance(data, Mapping) or data.get("kind") != KIND_CHARACTER:
            raise ProfileError("not a character")
        known = {item.name for item in fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        try:
            values["references"] = tuple(CharacterReference(**i) for i in data["references"])
            values["loras"] = tuple(CharacterLora(**i) for i in data["loras"])
            values["views"] = tuple(CharacterView(**i) for i in data.get("views", ()))
            return cls(**values)
        except (KeyError, TypeError) as exc:
            raise ProfileError(f"not a readable character: {exc}") from exc


#: The fields a caller may set; the id, revision and time are the shelf's.
EDITABLE_FIELDS = frozenset(
    item.name
    for item in fields(Character)
    if item.name not in ("character_id", "revision", "created_at", "schema_version")
)


HIDDEN_NAME = "Hidden (adult content)"


def hidden_in_sfw(character: Character, mode: Any) -> bool:
    """Whether SFW mode hides ``character``: a character not marked ``sfw`` is hidden when the mode is SFW. The PC tab
    and the phone's characters section both ask this."""

    sfw = normalize_content_visibility_mode(mode) is ContentVisibilityMode.SFW
    return sfw and character.content != "sfw"


def start_picture(character: Character) -> CharacterReference | None:
    """The picture a clip of this character starts from: the first of its reference pictures (their order is saved)."""

    return character.references[0] if character.references else None


def setup_missing(character: Character) -> tuple[str, ...]:
    """What still keeps the character in its set-up step, in plain words; empty when set-up is done."""

    checks = (
        (character.trigger, "trigger word"),
        (character.class_word, "class word"),
        (character.build_phrase, "build phrase"),
        (character.confirmed_adult, "confirmation that the character is an adult"),
        (character.confirmed_ai_generated, "confirmation that the character is AI-generated"),
        (character.references, "at least one reference picture"),
    )
    return tuple(label for value, label in checks if not value)


@dataclass(frozen=True)
class ArchivedCharacter:
    """An archived character: every revision is still there."""

    entry_id: str
    character_id: str
    archived_at: str
    #: The newest readable revision (``None`` when no revision file could be read).
    latest: Character | None


class CharacterShelf:
    """Characters in a ``GenerationProfileStore``'s directory, kept by its rules."""

    def __init__(self, store: GenerationProfileStore | None = None) -> None:
        self._store = store if store is not None else GenerationProfileStore()

    @property
    def store(self) -> GenerationProfileStore:
        return self._store

    def _base(self) -> Path:
        return self._store.root / "profiles" / KIND_CHARACTER

    def _directory(self, character_id: str) -> Path:
        if not _ID_RE.match(character_id):
            raise ProfileError(f"'{character_id}' is not a storable character id")
        return self._base() / character_id

    def home(self, character_id: str) -> Path:
        """The character's own folder (pictures and step runs); it stays in place when the record is archived."""

        self._directory(character_id)
        return self._store.root / "characters" / character_id

    def reference_path(self, character_id: str, reference: CharacterReference) -> Path:
        return self.home(character_id) / "refs" / reference.file

    def view_path(self, character_id: str, view: CharacterView) -> Path:
        return self.home(character_id) / "views" / view.file

    # ------------------------------------------------------------------ reading

    @staticmethod
    def _numbered(directory: Path) -> list[tuple[int, Path]]:
        """The revision files of a directory, newest first (not read)."""

        if not directory.is_dir():
            return []
        found = [
            (int(match.group(1)), path)
            for path in directory.iterdir()
            if (match := _REVISION_RE.match(path.name))
        ]
        return sorted(found, reverse=True)

    def _read_all(self, directory: Path, character_id: str) -> Iterator[Character]:
        """The valid revisions, newest first; an unreadable file is skipped and reported."""

        for number, path in self._numbered(directory):
            try:
                character = Character.from_dict(json.loads(path.read_text(encoding="utf-8")))
                if (character.character_id, character.revision) != (character_id, number):
                    raise ProfileError("file name and content disagree")
            except (OSError, ValueError, ProfileError) as exc:
                self._store._note(f"skipped {KIND_CHARACTER}/{character_id}/{path.name}: {exc}")
                continue
            yield character

    def revisions(self, character_id: str) -> list[Character]:
        """Valid revisions, oldest first."""

        return list(self._read_all(self._directory(character_id), character_id))[::-1]

    def latest(self, character_id: str) -> Character | None:
        return next(self._read_all(self._directory(character_id), character_id), None)

    def list_latest(self) -> list[Character]:
        """Every character that is not archived, in the pickers' order of names."""

        base = self._base()
        if not base.is_dir():
            return []
        found = [
            character
            for directory in base.iterdir()
            if directory.is_dir()
            and _ID_RE.match(directory.name)
            and (character := self.latest(directory.name)) is not None
        ]
        return sorted(found, key=lambda item: (picker_key(item.name), item.character_id))

    def archived(self) -> list[ArchivedCharacter]:
        """The archived characters, newest first."""

        return [
            ArchivedCharacter(
                entry_id=item["entry_id"],
                character_id=item["profile_id"],
                archived_at=item["deleted_at"],
                latest=next(self._read_all(item["path"], item["profile_id"]), None),
            )
            for item in self._store.archived(KIND_CHARACTER)
        ]

    def start_picture_path(self, character: Character) -> Path | None:
        """The file of ``start_picture``, when it is there and still the picture that was saved."""

        reference = start_picture(character)
        if reference is None:
            return None
        path = self.reference_path(character.character_id, reference)
        try:
            return path if sha256_file(path) == reference.sha256 else None
        except OSError:
            return None

    def reference_problems(self, character: Character) -> list[str]:
        """The reference pictures whose copy is missing or no longer the approved bytes, by file name."""

        problems = []
        for reference in character.references:
            path = self.reference_path(character.character_id, reference)
            try:
                if sha256_file(path) != reference.sha256:
                    problems.append(f"{reference.file} has changed")
            except FileNotFoundError:
                problems.append(f"{reference.file} is missing")
            except OSError as exc:
                problems.append(f"{reference.file} could not be read ({exc})")
        return problems

    def missing_pictures(self, character: Character) -> int:
        """How many reference pictures have no copy any more. Cheap enough for every draw: nothing is hashed."""

        return sum(
            not self.reference_path(character.character_id, item).is_file()
            for item in character.references
        )

    # ------------------------------------------------------------------ writing

    @staticmethod
    def read_picture(source: Path) -> tuple[CharacterReference, bytes]:
        """The bytes of one picture and the content name its copy gets. Nothing is written."""

        try:
            data = source.read_bytes()
            with Image.open(io.BytesIO(data)) as image:
                suffix = _SUFFIXES.get(str(image.format))
                image.verify()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ProfileStoreError(f"{source.name} could not be read as a picture.") from exc
        if suffix is None:
            raise ProfileStoreError(f"{source.name} is not a PNG, JPEG or WebP picture.")
        digest = hashlib.sha256(data).hexdigest()
        return CharacterReference(f"{digest[:16]}{suffix}", digest, note=source.name), data

    def keep_view(
        self, character_id: str, source: Path, sha256: str, angle: str, reference: str, run: str
    ) -> CharacterView | None:
        """Copy an approved angle to the character's folder; ``None`` when it is no longer the picture approved.

        The caller puts the view in the record with ``save``."""

        if not source.is_file():
            return None
        read, data = self.read_picture(source)
        if read.sha256 != sha256:
            return None
        view = CharacterView(angle, read.file, sha256, reference, run)
        target = self.view_path(character_id, view)
        try:
            if not target.is_file() or sha256_file(target) != sha256:
                atomic_publish_bytes(target, data)
        except OSError as exc:
            raise ProfileStoreError(f"Could not keep an approved angle: {exc}") from exc
        return view

    def _copy_picture(self, character_id: str, reference: CharacterReference, data: bytes) -> bool:
        """Write the copy of one picture that was read; ``False`` when it was already there."""

        target = self.reference_path(character_id, reference)
        try:
            if not target.exists():
                atomic_publish_bytes(target, data)
                return True
            if sha256_file(target) != reference.sha256:
                raise ProfileStoreError(
                    f"The kept copy {target.name} has changed; it was not overwritten."
                )
        except OSError as exc:
            raise ProfileStoreError(f"Could not copy {reference.note}: {exc}") from exc
        return False

    def _publish(
        self,
        build: Callable[[tuple[CharacterReference, ...]], Character],
        kept: tuple[CharacterReference, ...],
        pictures: Iterable[str | Path],
    ) -> Character:
        """Write the revision, or nothing: every picture is read before the first is copied, and the copies this call
        made are taken away again when a later one, or the revision, cannot be written."""

        character = build(kept)  # a refused field is refused before any picture is read
        character_id = character.character_id
        references = kept
        copies: list[tuple[CharacterReference, bytes]] = []
        for source in pictures:
            read, data = self.read_picture(Path(source))
            copies.append((read, data))
            if all(item.sha256 != read.sha256 for item in references):
                references += (read,)
                character = build(references)
        path = self._directory(character_id) / f"r{character.revision:04d}.json"
        written: list[Path] = []
        try:
            for reference, data in copies:
                if self._copy_picture(character_id, reference, data):
                    written.append(self.reference_path(character_id, reference))
            try:
                atomic_publish_json(path, character.to_dict(), indent=2, ensure_ascii=False)
            except (OSError, TypeError, ValueError) as exc:
                raise ProfileStoreError(f"Could not save the character: {exc}") from exc
        except ProfileStoreError:
            for copy in written:
                with suppress(OSError):
                    copy.unlink()
            raise
        return character

    @staticmethod
    def _checked(changes: Mapping[str, Any]) -> dict[str, Any]:
        unknown = set(changes) - EDITABLE_FIELDS
        if unknown:
            raise ProfileError(f"not a character field: {', '.join(sorted(unknown))}")
        return dict(changes)

    def create(self, name: str, *, pictures: Iterable[str | Path] = (), **values: Any) -> Character:
        """A new character at revision 1. ``pictures`` are copied into its folder."""

        first = Character(f"char-{uuid.uuid4().hex[:12]}", 1, name, created_at=self._store.now())
        changes = self._checked(values)
        kept = tuple(changes.pop("references", ()))
        with self._store.state.lock:
            character = self._publish(
                lambda refs: replace(first, **changes, references=refs), kept, pictures
            )
        self._store.state.wrote()
        return character

    def save(
        self,
        character_id: str,
        *,
        expected_revision: int,
        pictures: Iterable[str | Path] = (),
        **values: Any,
    ) -> Character:
        """The next revision with ``values`` changed; ``pictures`` are copied and added to the references.

        ``RecipeGone`` when the character is not stored (a save never brings an archived one back), ``RecipeChanged``
        when ``expected_revision`` is not its newest.
        """

        changes = self._checked(values)
        with self._store.state.lock:
            newest = self._current(character_id, expected_revision)
            # Past an unreadable newer file too: a written revision is never replaced.
            changes["revision"] = self._numbered(self._directory(character_id))[0][0] + 1
            changes["created_at"] = self._store.now()
            changes.setdefault("phone_receipt", "")
            kept = tuple(changes.pop("references", newest.references))
            character = self._publish(
                lambda refs: replace(newest, **changes, references=refs), kept, pictures
            )
        self._store.state.wrote()
        return character

    def _current(self, character_id: str, expected_revision: int) -> Character:
        if not self._directory(character_id).is_dir():
            raise RecipeGone("This character is no longer in the list; it was not changed.")
        newest = self.latest(character_id)
        if newest is None:
            raise ProfileStoreError("This character has no readable revision; it was not changed.")
        if newest.revision != expected_revision:
            raise RecipeChanged(
                f"{newest.name} is at revision {newest.revision}, not {expected_revision}; "
                "it was not changed."
            )
        return newest

    def archive(self, character_id: str, *, expected_revision: int, surface: str = "") -> str:
        """Move the record, every revision, to the archive; its pictures and step runs stay where they are."""

        with self._store.state.lock:
            self._current(character_id, expected_revision)
            moved = self._store.archive_profile(KIND_CHARACTER, character_id, surface=surface)
        if moved is None:
            raise RecipeGone("This character is no longer in the list.")
        self._store.state.wrote()
        return moved.name

    def restore(self, entry_id: str) -> Character | None:
        """Move an archived character back, every revision as it was."""

        return self.latest(self._store.restore_archived(KIND_CHARACTER, entry_id))


__all__ = [
    "CLASS_WORDS",
    "CONTENT_RATINGS",
    "DEFAULT_FOCUS",
    "FOCUS_PARTS",
    "KIND_CHARACTER",
    "LORA_KINDS",
    "LORA_TYPES",
    "LORA_TYPES_READY",
    "MAX_REFERENCES",
    "ArchivedCharacter",
    "Character",
    "CharacterLora",
    "CharacterReference",
    "CharacterShelf",
    "CharacterView",
    "setup_missing",
    "sha256_file",
]
