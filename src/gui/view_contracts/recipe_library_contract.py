"""RECIPES-3 RC-1: what the desktop Recipes tab shows and edits, without Tk.

The list is the clip recipes in the owner's order, grouped by clip form (a recipe that holds only motion words, and
optionally a preset, goes to the closed **Saved motion words** group so the star button does not bury real recipes). The
editor is built **only** from the clip form's descriptors (``recipe_forms.clip_form``): one :class:`FieldSpec` per
descriptor, so a new descriptor appears on the desktop and the phone together. Every field has a *Not set* state, meaning
"the recipe leaves this alone".

Pure functions over plain data. Nothing here reads a store, builds a job or touches a widget.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from src.video.ltx25_loras import LTX_LORA_RECIPE_SHA

NOT_SET: Final = "Not set"
TOGGLE_ON: Final = "On"
TOGGLE_OFF: Final = "Off"
SEED_NEW: Final = "New"
UNAVAILABLE_SUFFIX: Final = " (not available)"
#: The desktop lists at most this many clip recipes and says when there are more (design 6.7).
LIST_MAX: Final = 500
HIDDEN_LABEL: Final = "Hidden"

TARGET_LABELS: Final[Mapping[str, str]] = {
    "make_video": "Make a clip",
    "rerun_clip": "Again with changes",
    "continue_clip": "Continue clip",
}
MOTION_GROUP: Final = "motion_words"
#: Group ids in display order, with the words the list and the New menu use.
GROUPS: Final[tuple[tuple[str, str], ...]] = (
    ("make_video", "Make a clip"),
    ("rerun_clip", "Again with changes"),
    ("continue_clip", "Continue clip"),
    (MOTION_GROUP, "Saved motion words"),
)
#: Groups the list shows open at first.
OPEN_GROUPS: Final = frozenset({"make_video", "rerun_clip", "continue_clip"})
FILTER_ALL: Final = "All forms"

#: The descriptor kinds the editor draws; any other kind is shown read-only so a new one never crashes the tab.
WIDGET_KINDS: Final[Mapping[str, str]] = {
    "choice": "choice",
    "toggle": "choice",
    "number": "entry",
    "integer": "entry",
    "seed": "entry",
    "text": "text",
}
_HELPER_KEY = re.compile(r"^helper_(\d+)(?:_(high|low))?$")
_WORD_KEYS: Final = ("prompt", "negative", "motion")


class _Unset:
    """The value of a field left *Not set*."""

    def __repr__(self) -> str:
        return "UNSET"

    def __bool__(self) -> bool:
        return False


UNSET: Final = _Unset()


# -- the list ---------------------------------------------------------------------------------------------------------


def group_of(target: str, values: Mapping[str, Any]) -> str:
    """The list group of a recipe: motion words and a preset only are *Saved motion words* (RD-9)."""

    keys = set(values)
    if "motion" in keys and keys <= {"motion", "preset"}:
        return MOTION_GROUP
    return target


def group_label(group_id: str) -> str:
    return dict(GROUPS).get(group_id, group_id)


def edited_text(created_at: str, surface: str) -> str:
    """``phone, 2 Dec 14:05`` or ``PC, ...``: the existing ``source`` and time (RD-12), no new wire member."""

    place = "phone" if surface == "phone" else "PC"
    try:
        moment = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except ValueError:
        return place
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return f"{place}, {moment.day} {moment:%b %H:%M}"


def _length_text(values: Mapping[str, Any]) -> str:
    seconds = values.get("duration_seconds")
    if isinstance(seconds, bool) or not isinstance(seconds, int | float):
        return ""
    return f"{seconds:g} s"


def summary_of(target: str, values: Mapping[str, Any], group: str) -> str:
    """A short line for the list: the length (and the hand-off for Continue), or the words of a motion-only recipe."""

    if group == MOTION_GROUP:
        words = str(values.get("motion") or "")
        return words if len(words) <= 60 else words[:57].rstrip() + "..."
    parts = []
    if target == "continue_clip" and values.get("frame"):
        parts.append(f"from {values['frame']}")
    length = _length_text(values)
    if length:
        parts.append(length)
    return ", ".join(parts) or "settings only"


def words_of(values: Mapping[str, Any]) -> str:
    """Everything a person reads in a recipe, for Find and for the content-visibility check."""

    return " ".join(str(values[key]) for key in _WORD_KEYS if values.get(key))


@dataclass(frozen=True)
class RecipeRow:
    recipe_id: str
    revision: int
    name: str
    target: str
    group: str
    summary: str
    edited: str
    #: Why the list shows a warning mark ("" for none).
    warning: str = ""
    #: In SFW mode a recipe the resolver classifies as not safe shows "Hidden" for its name and words.
    hidden: bool = False


@dataclass(frozen=True)
class GroupView:
    group_id: str
    label: str
    rows: tuple[RecipeRow, ...]
    open: bool

    @property
    def title(self) -> str:
        return f"{self.label} ({len(self.rows)})"


@dataclass(frozen=True)
class ListView:
    groups: tuple[GroupView, ...]
    #: Recipes beyond ``LIST_MAX`` that are not listed.
    hidden_by_limit: int = 0

    def ids(self) -> tuple[str, ...]:
        return tuple(row.recipe_id for group in self.groups for row in group.rows)


def row_for(recipe: Any, *, warning: str = "", visible: bool = True) -> RecipeRow:
    """One list row for a ``VideoRecipe`` (any object with the same members)."""

    values = recipe.values
    group = group_of(recipe.target, values)
    surface = str(recipe.provenance.get("surface") or "")
    if not visible:
        return RecipeRow(
            recipe.recipe_id,
            recipe.revision,
            HIDDEN_LABEL,
            recipe.target,
            group,
            HIDDEN_LABEL,
            edited_text(recipe.created_at, surface),
            warning,
            True,
        )
    return RecipeRow(
        recipe.recipe_id,
        recipe.revision,
        recipe.name,
        recipe.target,
        group,
        summary_of(recipe.target, values, group),
        edited_text(recipe.created_at, surface),
        warning,
    )


def build_list(
    recipes: Iterable[Any],
    *,
    query: str = "",
    form_filter: str = FILTER_ALL,
    warnings: Mapping[str, str] | None = None,
    is_visible: Callable[[Any], bool] | None = None,
    open_groups: Iterable[str] | None = None,
) -> ListView:
    """The groups of the recipes in the order given (the owner's order), narrowed by Find and the form filter.

    Find matches the name and the words, every word of the query; a hidden recipe matches nothing it hides.
    ``open_groups`` is the groups the person has open (default: the three forms).
    """

    warnings = warnings or {}
    tokens = [token for token in query.casefold().split() if token]
    listed: list[Any] = list(recipes)
    skipped = max(0, len(listed) - LIST_MAX)
    open_now = set(OPEN_GROUPS if open_groups is None else open_groups)
    rows_by_group: dict[str, list[RecipeRow]] = {group_id: [] for group_id, _label in GROUPS}
    for recipe in listed[:LIST_MAX]:
        visible = True if is_visible is None else bool(is_visible(recipe))
        row = row_for(recipe, warning=warnings.get(recipe.recipe_id, ""), visible=visible)
        if form_filter != FILTER_ALL and row.group != form_filter:
            continue
        if tokens:
            haystack = (
                HIDDEN_LABEL if row.hidden else f"{recipe.name} {words_of(recipe.values)}"
            ).casefold()
            if not all(token in haystack for token in tokens):
                continue
        rows_by_group.setdefault(row.group, []).append(row)
    groups = tuple(
        GroupView(group_id, label, tuple(rows_by_group.get(group_id, ())), group_id in open_now)
        for group_id, label in GROUPS
        if rows_by_group.get(group_id) or (form_filter == FILTER_ALL and not tokens)
    )
    return ListView(groups, skipped)


def move_in_group(ids: Sequence[str], recipe_id: str, delta: int) -> list[str] | None:
    """``ids`` (one group, in order) with ``recipe_id`` moved ``delta`` places; ``None`` when it cannot move."""

    order = list(ids)
    if recipe_id not in order:
        return None
    index = order.index(recipe_id)
    target = index + delta
    if not 0 <= target < len(order) or delta == 0:
        return None
    order[index], order[target] = order[target], order[index]
    return order


def copy_name(name: str, taken: Iterable[str], limit: int = 60) -> str:
    """``name copy``, then ``name copy 2``...: a name not in ``taken``, at most ``limit`` characters."""

    used = {" ".join(item.split()).casefold() for item in taken}
    suffixes = [" copy", *(f" copy {number}" for number in range(2, 1000))]
    for suffix in suffixes:
        candidate = name[: max(1, limit - len(suffix))].rstrip() + suffix
        if " ".join(candidate.split()).casefold() not in used:
            return candidate
    return name[: limit - 5] + " copy"


def same_name(first: str, second: str) -> bool:
    """The phone's own test: whatever the case and spacing."""

    return " ".join(first.split()).casefold() == " ".join(second.split()).casefold()


# -- the editor -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FieldSpec:
    """One descriptor of a clip form as the editor draws it."""

    key: str
    label: str
    kind: str
    group: str = "basic"
    choices: tuple[tuple[str, str], ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    max_length: int | None = None
    unit: str = ""
    help: str = ""

    @property
    def widget(self) -> str:
        """``choice``, ``entry``, ``text`` or ``readonly`` (a kind this tab does not know)."""

        return WIDGET_KINDS.get(self.kind, "readonly")

    @property
    def helper(self) -> tuple[int, str] | None:
        """``(slot number, "" | "high" | "low")`` for a helper LoRA key, else ``None``."""

        found = _HELPER_KEY.match(self.key)
        return (int(found.group(1)), found.group(2) or "") if found else None


def field_specs(form: Mapping[str, Any]) -> tuple[FieldSpec, ...]:
    """The descriptors of one clip form, in the form's order. No field list is written here."""

    specs = []
    for item in form.get("settings", ()):
        choices = tuple(
            (str(choice), str(choice))
            if isinstance(choice, str)
            else (str(choice.get("id")), str(choice.get("label") or choice.get("id")))
            for choice in item.get("choices") or ()
        )
        specs.append(
            FieldSpec(
                key=str(item["key"]),
                label=str(item.get("label") or item["key"]),
                kind=str(item.get("kind") or ""),
                group=str(item.get("group") or "basic"),
                choices=choices,
                minimum=item.get("min"),
                maximum=item.get("max"),
                max_length=item.get("max_length"),
                unit=str(item.get("unit") or ""),
                help=str(item.get("help") or ""),
            )
        )
    return tuple(specs)


def unsupported_kinds(specs: Iterable[FieldSpec]) -> tuple[str, ...]:
    """Kinds among ``specs`` that have no widget (a test fails when a published form has one)."""

    return tuple(sorted({spec.kind for spec in specs if spec.widget == "readonly"}))


def choice_options(spec: FieldSpec, current: Any = UNSET) -> list[tuple[str, Any]]:
    """``[(shown text, value)]`` for a choice or toggle field, *Not set* first. A stored value the PC does not offer
    stays selectable as ``"<value> (not available)"``."""

    if spec.kind == "toggle":
        options: list[tuple[str, Any]] = [(TOGGLE_ON, True), (TOGGLE_OFF, False)]
    else:
        options = [(label, ident) for ident, label in spec.choices]
    shown: list[tuple[str, Any]] = [(NOT_SET, UNSET), *options]
    if spec.kind != "toggle" and current is not UNSET and current not in {v for _t, v in options}:
        shown.append((f"{current}{UNAVAILABLE_SUFFIX}", current))
    return shown


def shown_text(spec: FieldSpec, value: Any) -> str:
    """What a field shows for a stored value (``UNSET`` or a missing value is empty or *Not set*)."""

    if spec.widget == "choice":
        for text, found in choice_options(spec, value):
            if found == value and type(found) is type(value):
                return text
        return NOT_SET
    if value is UNSET or value is None:
        return ""
    if spec.kind == "seed":
        return SEED_NEW if value in ("random", -1) else str(value)
    if spec.widget == "entry":
        return f"{value:g}" if isinstance(value, float) else str(value)
    return str(value)


@dataclass(frozen=True)
class ParsedField:
    value: Any
    #: A sentence for the operator when the text cannot be read (the field is not saved until it is fixed).
    error: str = ""
    #: A pasted line break was turned into a space (RD-6).
    line_breaks: bool = False


def parse_text(spec: FieldSpec, text: str, current: Any = UNSET) -> ParsedField:
    """The value a field's text stands for. Empty or *Not set* is ``UNSET``; the bounds are the PC's check."""

    raw = text.strip()
    if spec.widget == "choice":
        for shown, value in choice_options(spec, current):
            if shown == text:
                return ParsedField(value)
        return ParsedField(UNSET)
    if spec.widget == "text":
        flat = " ".join(text.split())
        return ParsedField(
            flat if flat else UNSET, line_breaks=flat != text.strip() and "\n" in text
        )
    if not raw or raw.casefold() == NOT_SET.casefold():
        return ParsedField(UNSET)
    if spec.kind == "seed":
        if raw.casefold() in {"new", "random", "-1"}:
            return ParsedField("random")
        if raw.isdigit():
            return ParsedField(int(raw))
        return ParsedField(UNSET, f"{spec.label}: a whole number, or New.")
    try:
        number = float(raw.replace(",", "."))
    except ValueError:
        return ParsedField(UNSET, f"{spec.label}: a number.")
    if spec.kind == "integer":
        if not number.is_integer():
            return ParsedField(UNSET, f"{spec.label}: a whole number.")
        return ParsedField(int(number))
    return ParsedField(number)


@dataclass(frozen=True)
class EditorValues:
    values: dict[str, Any]
    errors: dict[str, str]
    line_breaks: tuple[str, ...] = ()


def values_from_texts(
    specs: Sequence[FieldSpec],
    texts: Mapping[str, str],
    current: Mapping[str, Any],
    *,
    dropped: Iterable[str] = (),
) -> EditorValues:
    """The recipe values the editor's boxes stand for, with a key the form no longer has carried as saved (the
    library's ``check`` keeps it; ``dropped`` are the ones the operator removed)."""

    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    breaks: list[str] = []
    known = {spec.key for spec in specs}
    for spec in specs:
        if spec.widget == "readonly":
            if spec.key in current:
                values[spec.key] = current[spec.key]
            continue
        parsed = parse_text(spec, texts.get(spec.key, ""), current.get(spec.key, UNSET))
        if parsed.error:
            errors[spec.key] = parsed.error
        elif parsed.value is not UNSET:
            values[spec.key] = parsed.value
        if parsed.line_breaks:
            breaks.append(spec.key)
    gone = set(dropped)
    for key, value in current.items():
        if key not in known and key not in gone:
            values[key] = value
    return EditorValues(values, errors, tuple(breaks))


def unused_keys(specs: Sequence[FieldSpec], values: Mapping[str, Any]) -> tuple[str, ...]:
    """Keys a recipe holds that its form no longer has (shown read-only under *No longer used*)."""

    known = {spec.key for spec in specs} | {LTX_LORA_RECIPE_SHA}
    return tuple(key for key in values if key not in known)


def changed_keys(newer: Mapping[str, Any], older: Mapping[str, Any]) -> tuple[str, ...]:
    """Keys whose value differs between two value sets (added or removed included), in a steady order."""

    keys = [*newer, *(key for key in older if key not in newer)]
    return tuple(key for key in keys if newer.get(key, UNSET) != older.get(key, UNSET))


def labels_for(specs: Sequence[FieldSpec], keys: Iterable[str]) -> str:
    """Plain words for a list of keys (``Prompt, Length``); a key the form lacks is named as stored."""

    names = {spec.key: spec.label for spec in specs}
    return ", ".join(names.get(key, key) for key in keys)


# -- conflicts (design 6.3) -------------------------------------------------------------------------------------------

#: What the editor offers in each conflict, in order.
CONFLICT_CHANGED: Final = ("load_theirs", "save_mine_newest", "save_mine_copy")
CONFLICT_GONE: Final = ("save_as_new", "close")
CONFLICT_DIRTY: Final = ("load_theirs", "keep_editing")
CONFLICT_LABELS: Final[Mapping[str, str]] = {
    "load_theirs": "Load theirs",
    "save_mine_newest": "Save mine as the newest",
    "save_mine_copy": "Save mine as a copy",
    "save_as_new": "Save as a new recipe",
    "close": "Close",
    "keep_editing": "Keep editing",
}


def surface_word(surface: str) -> str:
    return "the phone" if surface == "phone" else "the PC"


def updated_note(surface: str, created_at: str) -> str:
    """``Updated from the phone, 14:05`` for a clean editor that reloaded."""

    stamp = edited_text(created_at, surface).split(", ", 1)[-1]
    return f"Updated from {surface_word(surface)}, {stamp}."


__all__ = [
    "CONFLICT_CHANGED",
    "CONFLICT_DIRTY",
    "CONFLICT_GONE",
    "CONFLICT_LABELS",
    "FILTER_ALL",
    "GROUPS",
    "HIDDEN_LABEL",
    "LIST_MAX",
    "MOTION_GROUP",
    "NOT_SET",
    "OPEN_GROUPS",
    "SEED_NEW",
    "TARGET_LABELS",
    "TOGGLE_OFF",
    "TOGGLE_ON",
    "UNAVAILABLE_SUFFIX",
    "UNSET",
    "WIDGET_KINDS",
    "EditorValues",
    "FieldSpec",
    "GroupView",
    "ListView",
    "ParsedField",
    "RecipeRow",
    "build_list",
    "changed_keys",
    "choice_options",
    "copy_name",
    "edited_text",
    "field_specs",
    "group_label",
    "group_of",
    "labels_for",
    "move_in_group",
    "parse_text",
    "row_for",
    "same_name",
    "shown_text",
    "summary_of",
    "surface_word",
    "unsupported_kinds",
    "unused_keys",
    "updated_note",
    "values_from_texts",
    "words_of",
]
