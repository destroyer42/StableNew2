"""RECIPES-3 RC-5: export clip recipes to one ``stablenew.clip_recipes.v1`` file and import such a file.

Toolkit-free, over the one write path (``src.app.clip_recipe_library``); it adds no store and no second library.

The file is one JSON object::

    {"schema": "stablenew.clip_recipes.v1", "exported_at": "...",
     "recipes": [{"name": ..., "target": ..., "settings_version": 1, "values": {...}}, ...]}

Only what a recipe *is* travels: its name, the clip form it is for, its form version and its values. Ids, revisions,
history, provenance, receipts and times stay behind, so a file never names where a recipe came from and an import never
reuses an identity.

Import is conservative (the choices the design left open):

* **Always new recipes.** An import never writes a revision of an existing recipe, so nothing a person saved is
  overwritten or superseded. A name already used for that form is imported as "name copy" (and said), unless that
  recipe holds exactly the same values, which is a duplicate and is skipped (and said).
* **Every entry goes through the library's own check**, as a save from the editor does: unknown settings, values this PC
  does not offer, helpers that could not run, file paths and file-naming tags in words, values out of shape are refused
  for that entry (the others still import); numbers outside a bound are moved to it and text is cut, both said.
* **The file is untrusted:** a size cap, a count cap, a nesting cap (the same on every platform), no duplicate keys, no NaN or Infinity, nothing but the four named
  members of an entry is read, and a file of another schema version is refused as a whole with a plain sentence.
* Order is not carried: imported recipes are new, so the library lists them first in their groups, newest first.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.app.clip_recipe_library import RecipeInvalid
from src.generation_profiles.contract import ProfileError
from src.generation_profiles.store import ProfileStoreError
from src.generation_profiles.video_recipes import NAME_MAX, VIDEO_TARGETS, VideoRecipe
from src.utils.atomic_io import atomic_write_text

__all__ = [
    "FILE_MAX_BYTES",
    "RECIPES_MAX",
    "SCHEMA",
    "ExportResult",
    "ImportItem",
    "ImportReport",
    "TransferError",
    "export_document",
    "export_file",
    "import_document",
    "import_file",
    "parse_file_text",
]

SCHEMA = "stablenew.clip_recipes.v1"
#: A file bigger than this is not a recipe file (500 recipes of 40 four-thousand-character values stay far under it).
FILE_MAX_BYTES = 4 * 1024 * 1024
#: The desktop's list bound (``recipe_library_contract.LIST_MAX``): more than this in one file is refused.
RECIPES_MAX = 500

#: A refusal code of the library's check, in a person's words (``{label}`` is the setting's label).
_CODE_TEXT = {
    "setting_unknown": "{label} is not a setting of this form",
    "setting_invalid": (
        "{label} holds a value this PC does not accept (not offered here, the wrong kind of value,"
        " or a file path or file tag)"
    ),
    "choice_unavailable": "{label} names something that is not installed on this PC",
}


class TransferError(ValueError):
    """The whole file or path is refused; the message is one plain sentence for the operator."""


@dataclass(frozen=True)
class ExportResult:
    path: str
    count: int


@dataclass(frozen=True)
class ImportItem:
    """What happened to one entry of the file. ``outcome``: imported, renamed, duplicate or skipped."""

    position: int
    name: str
    outcome: str
    detail: str = ""
    #: The name the recipe now has (differs from ``name`` when it was renamed).
    stored_name: str = ""
    recipe_id: str = ""
    #: Things moved or cut to fit, said as sentences (the entry was still imported).
    adjusted: tuple[str, ...] = ()

    def line(self) -> str:
        title = f"“{self.name}”" if self.name else f"Entry {self.position}"
        if self.outcome == "imported":
            text = f"Imported {title}"
        elif self.outcome == "renamed":
            text = f"Imported {title} as “{self.stored_name}” ({self.detail})"
        else:
            text = f"Skipped {title}: {self.detail}"
        if self.adjusted:
            text += f". Adjusted: {'; '.join(self.adjusted)}"
        return text + ("" if text.endswith(".") else ".")


@dataclass(frozen=True)
class ImportReport:
    items: tuple[ImportItem, ...] = field(default_factory=tuple)

    def _count(self, *outcomes: str) -> int:
        return sum(1 for item in self.items if item.outcome in outcomes)

    @property
    def imported(self) -> int:
        """Recipes made, renamed ones included."""

        return self._count("imported", "renamed")

    @property
    def renamed(self) -> int:
        return self._count("renamed")

    @property
    def duplicates(self) -> int:
        return self._count("duplicate")

    @property
    def skipped(self) -> int:
        return self._count("skipped")

    @property
    def recipe_ids(self) -> tuple[str, ...]:
        return tuple(item.recipe_id for item in self.items if item.recipe_id)

    def summary(self) -> str:
        parts = [f"{self.imported} imported"]
        if self.renamed:
            parts.append(f"{self.renamed} of them renamed")
        if self.duplicates:
            parts.append(f"{self.duplicates} already in the library")
        if self.skipped:
            parts.append(f"{self.skipped} skipped")
        return ", ".join(parts) + "."

    def text(self) -> str:
        """The summary and one line for every entry that was not a plain import."""

        lines = [self.summary()]
        lines.extend(
            item.line() for item in self.items if item.outcome != "imported" or item.adjusted
        )
        return "\n".join(lines)


# -- export -----------------------------------------------------------------------------------------------------------


def export_document(
    recipes: Iterable[VideoRecipe], *, exported_at: str | None = None
) -> dict[str, Any]:
    """The file's content for ``recipes`` (their newest revisions), in the order given."""

    moment = exported_at or datetime.now(UTC).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )
    return {
        "schema": SCHEMA,
        "exported_at": moment,
        "recipes": [
            {
                "name": recipe.name,
                "target": recipe.target,
                "settings_version": recipe.settings_version,
                "values": dict(recipe.values),
            }
            for recipe in recipes
        ],
    }


def export_file(
    library: Any, path: str | Path, recipe_ids: Sequence[str] | None = None
) -> ExportResult:
    """Write the library's clip recipes (all, or those ``recipe_ids`` names, in the owner's order) to ``path``.

    ``TransferError`` when there is nothing to write or the file cannot be written. Run it off the Tk thread.
    """

    entries = library.snapshot().entries
    if recipe_ids is not None:
        wanted = set(recipe_ids)
        entries = tuple(recipe for recipe in entries if recipe.recipe_id in wanted)
    if not entries:
        raise TransferError("There are no recipes to export.")
    text = json.dumps(export_document(entries), indent=2, ensure_ascii=False) + "\n"
    try:
        atomic_write_text(path, text)
    except OSError as error:
        raise TransferError(f"The file could not be written: {error.strerror or error}") from error
    return ExportResult(str(path), len(entries))


# -- reading a file ---------------------------------------------------------------------------------------------------


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError(f"the key “{key}” appears twice")
        found[key] = value
    return found


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a number a recipe can hold")


#: A recipe file is shallow (file, list, entry, values); anything deeper is not one.
NESTING_MAX = 32
_BRACKETS = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{}]')


def _too_deep(text: str) -> bool:
    """Whether brackets outside strings nest deeper than ``NESTING_MAX`` (checked before parsing, on every platform)."""

    depth = 0
    for found in _BRACKETS.finditer(text):
        char = found.group()
        if char in "[{":
            depth += 1
            if depth > NESTING_MAX:
                return True
        elif char in "]}":
            depth -= 1
    return False


def parse_file_text(text: str) -> list[Any]:
    """The entries of a recipe file's text, or ``TransferError`` saying why the file as a whole is refused."""

    if _too_deep(text):
        raise TransferError(
            f"This is not a readable recipe file (it nests deeper than {NESTING_MAX} levels)."
        )
    try:
        document = json.loads(
            text, object_pairs_hook=_no_duplicate_keys, parse_constant=_no_constant
        )
    except (ValueError, RecursionError) as error:
        raise TransferError(f"This is not a readable recipe file ({error}).") from error
    if not isinstance(document, dict) or not isinstance(document.get("schema"), str):
        raise TransferError("This is not a StableNew clip recipe file.")
    schema = document["schema"]
    if schema != SCHEMA:
        if schema.startswith("stablenew.clip_recipes."):
            raise TransferError(
                f"This file is “{schema}”; this StableNew reads “{SCHEMA}”. Export it again"
                " from the StableNew that made it, or update this one."
            )
        raise TransferError("This is not a StableNew clip recipe file.")
    entries = document.get("recipes")
    if not isinstance(entries, list):
        raise TransferError("The recipe file has no list of recipes.")
    if not entries:
        raise TransferError("The recipe file holds no recipes.")
    if len(entries) > RECIPES_MAX:
        raise TransferError(
            f"The recipe file holds {len(entries)} recipes; at most {RECIPES_MAX} can be imported at once."
        )
    return entries


def _read_text(path: str | Path) -> str:
    try:
        with Path(path).open("rb") as handle:
            data = handle.read(FILE_MAX_BYTES + 1)
    except OSError as error:
        raise TransferError(f"The file could not be read: {error.strerror or error}") from error
    if len(data) > FILE_MAX_BYTES:
        raise TransferError("The file is too big to be a recipe file.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise TransferError("This is not a readable recipe file (it is not UTF-8 text).") from error


# -- import -----------------------------------------------------------------------------------------------------------


def _same(first: str, second: str) -> bool:
    return " ".join(first.split()).casefold() == " ".join(second.split()).casefold()


def _copy_name(name: str, taken: Iterable[str]) -> str:
    used = {" ".join(item.split()).casefold() for item in taken}
    for suffix in (" copy", *(f" copy {number}" for number in range(2, 1000))):
        candidate = name[: max(1, NAME_MAX - len(suffix))].rstrip() + suffix
        if " ".join(candidate.split()).casefold() not in used:
            return candidate
    return name[: NAME_MAX - 5] + " copy"


def _is_this_or_its_copy(existing: str, name: str) -> bool:
    """Whether ``existing`` is ``name`` or a name an earlier import gave it ("name copy", "name copy 2")."""

    have = " ".join(existing.split()).casefold()
    want = " ".join(name.split()).casefold()
    if have == want:
        return True
    if not have.startswith(f"{want} copy"):
        return False
    rest = have[len(want) + len(" copy") :]
    return rest == "" or (rest.startswith(" ") and rest[1:].isdigit())


def _label(form: Mapping[str, Any], key: str) -> str:
    for setting in form.get("settings", ()):
        if setting.get("key") == key:
            return f"“{setting.get('label') or key}”"
    return f"“{key}”"


def _why_refused(
    library: Any,
    target: str,
    form: Mapping[str, Any],
    values: Mapping[str, Any],
    error: RecipeInvalid,
) -> str:
    """The refusal in words, naming the first setting the library's own check refuses on its own."""

    for key, value in values.items():
        try:
            library.check(target, {key: value})
        except RecipeInvalid as single:
            template = _CODE_TEXT.get(single.code)
            if template is not None:
                return template.format(label=_label(form, key))
            return f"{_label(form, key)} was refused ({single.code})"
    template = _CODE_TEXT.get(error.code)
    if template is not None:
        return template.format(label="A setting")
    return f"its settings together were refused ({error.code})"


def _name_problem(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        return "it has no name"
    if len(name.strip()) > NAME_MAX:
        return f"its name is longer than {NAME_MAX} characters"
    if any(ord(char) < 32 or ord(char) == 127 for char in name):
        return "its name has control characters"
    return ""


def import_document(
    library: Any,
    entries: Sequence[Any],
    *,
    forms: Mapping[str, Any] | None = None,
    surface: str = "desktop",
) -> ImportReport:
    """Make a new recipe of every entry that passes the library's check; report every entry. Run off the Tk thread."""

    found_forms = dict(forms) if forms is not None else library.forms()
    taken: list[tuple[str, str, dict[str, Any]]] = [
        (recipe.target, recipe.name, dict(recipe.values)) for recipe in library.snapshot().entries
    ]
    items: list[ImportItem] = []
    for position, entry in enumerate(entries, start=1):
        items.append(_one(library, found_forms, taken, position, entry, surface))
    return ImportReport(tuple(items))


def _one(
    library: Any,
    forms: Mapping[str, Any],
    taken: list[tuple[str, str, dict[str, Any]]],
    position: int,
    entry: Any,
    surface: str,
) -> ImportItem:
    def skipped(name: str, detail: str) -> ImportItem:
        return ImportItem(position, name, "skipped", detail)

    if not isinstance(entry, Mapping):
        return skipped("", "it is not a recipe")
    raw_name = entry.get("name")
    shown = raw_name.strip()[:NAME_MAX] if isinstance(raw_name, str) else ""
    problem = _name_problem(raw_name)
    if problem:
        return skipped(shown if not problem.startswith("its name has control") else "", problem)
    name = str(raw_name).strip()
    target = entry.get("target")
    if target not in VIDEO_TARGETS:
        return skipped(name, "it is for a form this StableNew does not have")
    values = entry.get("values")
    version = entry.get("settings_version")
    if not isinstance(values, Mapping) or type(version) is not int or version < 1:
        return skipped(name, "its settings are not in the recipe file's shape")
    form = forms.get(target)
    if form is None:
        return skipped(name, "this PC cannot check that form, so it cannot accept its recipes")
    current = int(form.get("settings_version") or 1)
    if version > current:
        return skipped(
            name,
            f"it was made for a newer version of the form (version {version}; this StableNew has {current})",
        )
    try:
        checked = library.check(target, dict(values))
    except RecipeInvalid as error:
        return skipped(name, _why_refused(library, target, form, dict(values), error))
    if not checked.values:
        return skipped(name, "it holds no settings")
    adjusted = tuple(
        f"{_label(form, key)} was moved or cut to fit" for key in sorted(checked.clamped)
    )
    stored_name, renamed = name, False
    for other_target, other_name, other_values in taken:
        if (
            other_target == target
            and _is_this_or_its_copy(other_name, name)
            and other_values == checked.values
        ):
            return ImportItem(
                position,
                name,
                "duplicate",
                "a recipe with this name and these settings is already in the library",
            )
    if any(t == target and _same(n, name) for t, n, _v in taken):
        stored_name = _copy_name(name, [n for t, n, _v in taken if t == target])
        renamed = True
    try:
        saved = library.save(
            stored_name,
            target,
            checked.values,
            surface=surface,
            settings_version=version,
            provenance={"made_as": "import"},
        )
    except (RecipeInvalid, ProfileError, ProfileStoreError, OSError) as error:
        return skipped(name, f"it could not be saved ({error})")
    taken.append((target, saved.name, dict(saved.values)))
    return ImportItem(
        position,
        name,
        "renamed" if renamed else "imported",
        "the name was already used for this form" if renamed else "",
        saved.name,
        saved.recipe_id,
        adjusted,
    )


def import_file(
    library: Any,
    path: str | Path,
    *,
    forms: Mapping[str, Any] | None = None,
    surface: str = "desktop",
) -> ImportReport:
    """Read ``path`` and import its recipes. ``TransferError`` refuses the whole file; nothing is written then."""

    entries = parse_file_text(_read_text(path))
    return import_document(library, entries, forms=forms, surface=surface)
