"""RECIPES-3 RC-0: the one write path for clip recipes and their order, on the desktop and the phone.

The phone's recipe handler, the Motion ideas window and (from RC-1) the desktop's Recipes tab all call this service. It
adds no store: it wraps ``GenerationProfileService.video_recipes`` and ``generation_profiles.recipe_order``, whose
writes already run under the profile directory's lock (``GenerationProfileStore.state``), so two writers cannot
supersede one another or bring a deleted recipe back:

* ``save`` names the revision it read (``expected_revision``): ``RecipeChanged`` when another writer got there first,
  ``RecipeGone`` when the recipe was deleted meanwhile. It never recreates a deleted recipe.
* ``delete`` moves the recipe, every revision, to the archive (``deleted()`` lists, ``restore`` brings it back).
* A replayed receipt is answered by what it already did, in whichever revision, archive entry or order it is found.
* ``check`` is the PC's own validation of a recipe's values against the form's current descriptors: a key that left the
  form and a value the PC no longer offers are carried as saved, with a warning, when they are not being changed.
* Every write bumps ``token`` and calls the listeners (on the writer's thread), so a reader knows what it shows is old.

Nothing here queues, compiles or builds a job, and nothing touches Tk: callers on the GUI thread run it on a worker.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from src.generation_profiles.contract import ProfileError
from src.generation_profiles.recipe_order import (
    RecipeOrder,
    load_order,
    merge_order,
    ordered,
    save_order,
)
from src.generation_profiles.store import RecipeChanged, RecipeGone
from src.generation_profiles.video_recipes import (
    VIDEO_TARGETS,
    ArchivedRecipe,
    VideoRecipe,
    VideoRecipeShelf,
)
from src.video.ltx25_loras import LTX_LORA_RECIPE_NAME, LTX_LORA_RECIPE_SHA

__all__ = [
    "ArchivedRecipe",
    "CheckResult",
    "ClipRecipeLibrary",
    "LibrarySnapshot",
    "RecipeChanged",
    "RecipeGone",
    "RecipeInvalid",
    "check_against",
    "library_for",
    "library_of",
]


class RecipeInvalid(ValueError):
    """The values cannot be saved. ``code`` is the phone's closed refusal code (``setting_invalid``, ...)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class CheckResult:
    """What a save would store."""

    #: The cleaned values, in the form's order, then what was carried.
    values: dict[str, Any]
    #: Keys moved to a bound, or text cut to its length.
    clamped: frozenset[str] = frozenset()
    #: Keys the form no longer has, carried as saved.
    carried: tuple[str, ...] = ()
    #: Plain sentences for the operator; never a refusal.
    warnings: tuple[str, ...] = ()
    #: Keys that are kept as saved although the PC no longer offers their value.
    unavailable: tuple[str, ...] = ()


@dataclass(frozen=True)
class LibrarySnapshot:
    """The clip recipes in the owner's order, with what a reader needs to know whether it is current."""

    entries: tuple[VideoRecipe, ...]
    order: tuple[str, ...]
    order_revision: int
    token: int
    #: Files the store skipped as unreadable or newer than this build (the last readable revision is used).
    notes: tuple[str, ...] = ()


def _offered(spec: Mapping[str, Any]) -> set[str]:
    return {
        item if isinstance(item, str) else str(item.get("id")) for item in spec.get("choices") or ()
    }


def _without_ltx_file(
    values: Mapping[str, Any], table: Mapping[str, Any], old: Mapping[str, Any]
) -> dict[str, Any]:
    """``values`` without what ``recipe_forms.settle_ltx_lora`` decides with the file itself: the LoRA's hash, and a
    newly chosen name the form's list does not hold (it may be too long for it)."""

    rest = {key: value for key, value in values.items() if key != LTX_LORA_RECIPE_SHA}
    setting, name = table.get(LTX_LORA_RECIPE_NAME), rest.get(LTX_LORA_RECIPE_NAME)
    if setting is not None and name != old.get(LTX_LORA_RECIPE_NAME):
        if name not in _offered(setting):
            rest.pop(LTX_LORA_RECIPE_NAME, None)
    return rest


def check_against(
    spec: Mapping[str, Any],
    values: Mapping[str, Any],
    previous: Mapping[str, Any] | None = None,
    rendered_version: int | None = None,
    *,
    drop_unused: Iterable[str] = (),
) -> CheckResult:
    """``values`` checked against one descriptor set, with the recipe's previous revision as the reference.

    A key the set no longer has is kept when ``previous`` holds it (an unchanged one, or one the sender left out),
    unless it is named in ``drop_unused``; a choice the PC no longer offers is kept when it equals the previous value.
    Anything else the set does not allow is refused as ``validate_settings`` refuses it (``SettingError``).
    """

    from src.app.phone_control.validate import validate_settings

    old = dict(previous or {})
    table = {setting["key"]: setting for setting in spec.get("settings", ())}
    values = _without_ltx_file(values, table, old)
    old.pop(LTX_LORA_RECIPE_SHA, None)
    dropped = set(drop_unused)
    kept: dict[str, Any] = {}
    warnings: list[str] = []
    unavailable: list[str] = []
    to_check: dict[str, Any] = {}
    for key, value in values.items():
        setting = table.get(key)
        if setting is None:
            if key in old and old[key] == value:
                kept[key] = value
                continue
            to_check[key] = value  # validate_settings says it is unknown
        elif (
            setting.get("kind") == "choice"
            and key in old
            and old[key] == value
            and value not in _offered(setting)
        ):
            kept[key] = value
            unavailable.append(key)
            label = setting.get("label") or key
            warnings.append(f"{label} “{value}” is not available on this PC; kept as saved.")
        else:
            to_check[key] = value
    carried = tuple(
        key for key in old if key not in table and key not in values and key not in dropped
    )
    for key in carried:
        kept[key] = old[key]
    kept = {key: value for key, value in kept.items() if key not in dropped}
    outcome = validate_settings(spec, to_check, rendered_version)
    found = {**outcome.values}
    # The form's order first, then what was carried or kept, so the same save always reads the same.
    ordered_values = {key: found[key] for key in table if key in found}
    ordered_values.update({key: value for key, value in found.items() if key not in ordered_values})
    ordered_values.update({key: value for key, value in kept.items() if key not in ordered_values})
    gone = tuple(key for key in kept if key not in table)
    if gone:
        warnings.append(
            "No longer used by this form, kept as saved: " + ", ".join(sorted(gone)) + "."
        )
    return CheckResult(
        ordered_values,
        outcome.clamped,
        tuple(sorted(gone)),
        tuple(warnings),
        tuple(sorted(unavailable)),
    )


def _helper_part(values: Mapping[str, Any]) -> dict[str, Any]:
    from src.app.phone_control import clip_helpers

    return {key: value for key, value in values.items() if key in clip_helpers.KEYS}


class ClipRecipeLibrary:
    """The one service over the clip recipes of one generation profile store (see the module docstring)."""

    def __init__(self, service: Any) -> None:
        self._service = service
        self._store = service.store
        self._shelf: VideoRecipeShelf = service.video_recipes

    # -- reading ---------------------------------------------------------------------------------------------------

    @property
    def token(self) -> int:
        """Grows with every write of the profile directory, by any writer; equal tokens mean nothing changed."""

        return int(self._store.state.changes)

    def snapshot(self) -> LibrarySnapshot:
        """The clip recipes in the owner's order (never ordered first, newest first), and the order's revision."""

        token = self.token
        order = load_order(self._store)
        entries = ordered(
            self._shelf.list_latest(),
            order.order,
            ident=lambda recipe: recipe.recipe_id,
            newest=lambda recipe: (recipe.created_at, recipe.recipe_id),
        )
        return LibrarySnapshot(
            tuple(entries), order.order, order.revision, token, tuple(self._store.diagnostics)
        )

    def list_latest(self) -> list[VideoRecipe]:
        """The newest revision of every clip recipe (the shelf's own reading, so a caller may take either)."""

        return self._shelf.list_latest()

    def load(self, recipe_id: str, revision: int | None = None) -> VideoRecipe | None:
        return self._shelf.load(recipe_id, revision)

    def history(self, recipe_id: str) -> list[VideoRecipe]:
        """Every readable revision, newest first."""

        return list(reversed(self._shelf.revisions(recipe_id)))

    def forms(self) -> dict[str, Any]:
        """``recipe_forms.clip_form`` for each clip form this PC can check (builds the engine catalog: not for Tk)."""

        from src.app.phone_control import recipe_forms

        found = {target: recipe_forms.clip_form(target) for target in VIDEO_TARGETS}
        return {target: form for target, form in found.items() if form is not None}

    def deleted(self) -> list[ArchivedRecipe]:
        return self._shelf.deleted()

    def find_by_receipt(self, receipt: str) -> VideoRecipe | None:
        return self._shelf.find_by_receipt(receipt)

    def deleted_by_receipt(self, receipt: str) -> ArchivedRecipe | None:
        return self._shelf.archived_by_receipt(receipt)

    def order_receipted(self, receipt: str) -> RecipeOrder | None:
        order = load_order(self._store)
        return order if receipt and receipt in order.receipts else None

    # -- checking --------------------------------------------------------------------------------------------------

    def check(
        self,
        target: str,
        values: Mapping[str, Any],
        previous: Mapping[str, Any] | None = None,
        *,
        rendered_version: int | None = None,
        drop_unused: Iterable[str] = (),
    ) -> CheckResult:
        """What a save of ``values`` for ``target`` would store, by the PC's own rules (``RecipeInvalid`` if none)."""

        from src.app.phone_control import recipe_forms
        from src.app.phone_control.plan import ActionRefused
        from src.app.phone_control.validate import SettingError

        spec = recipe_forms.clip_form(target) if target in VIDEO_TARGETS else None
        if spec is None:
            raise RecipeInvalid("setting_unknown", f"'{target}' cannot be checked on this PC")
        try:
            result = check_against(
                spec, values, previous, rendered_version, drop_unused=drop_unused
            )
            if _helper_part(result.values) != _helper_part(previous or {}):
                recipe_forms.check_helpers(target, result.values)
            result = replace(
                result,
                values=recipe_forms.settle_ltx_lora(target, result.values, values, previous or {}),
            )
        except SettingError as error:
            raise RecipeInvalid(error.code) from error
        except ActionRefused as refusal:
            hint = str((refusal.settings or {}).get("hint") or "")
            raise RecipeInvalid(refusal.detail, hint) from refusal
        return result

    # -- writing ---------------------------------------------------------------------------------------------------

    def save(
        self,
        name: str,
        target: str,
        values: Mapping[str, Any],
        *,
        expected_revision: int | None = None,
        recipe_id: str | None = None,
        surface: str = "",
        receipt: str = "",
        settings_version: int = 1,
        provenance: Mapping[str, Any] | None = None,
        validate: bool = False,
    ) -> VideoRecipe:
        """A new recipe, or the next revision of ``recipe_id`` (which must be the revision ``expected_revision``).

        ``RecipeChanged``, ``RecipeGone`` and ``RecipeInvalid`` refuse and write nothing. With ``validate`` the values
        go through :meth:`check` first (the caller that already checked them against its own descriptors, as the phone
        handler does, leaves it off). A receipt a revision already carries returns that revision.
        """

        given = dict(provenance or {})
        surface = surface or str(given.pop("surface", "") or "desktop")
        stored = {**given, "surface": surface}
        if receipt:
            stored["receipt"] = receipt
        previous = None
        if validate:
            if recipe_id is not None:
                previous = self._shelf.load(recipe_id)
            values = self.check(target, values, previous.values if previous else None).values
        try:
            return self._shelf.save(
                name,
                target,
                values,
                settings_version=settings_version,
                recipe_id=recipe_id,
                provenance=stored,
                expected_revision=expected_revision,
            )
        except ProfileError as error:
            raise RecipeInvalid("setting_invalid", str(error)) from error

    def delete(
        self,
        recipe_id: str,
        *,
        expected_revision: int | None = None,
        surface: str = "",
        receipt: str = "",
    ) -> ArchivedRecipe:
        """Move the recipe to the archive. A receipt that already did so returns that entry; a recipe that is not
        stored is ``RecipeGone``."""

        replay = self._shelf.archived_by_receipt(receipt)
        if replay is not None:
            return replay
        entry = self._shelf.archive(
            recipe_id, expected_revision=expected_revision, surface=surface, receipt=receipt
        )
        if entry is None:
            raise RecipeGone(f"{recipe_id} is not stored")
        return entry

    def restore(self, entry_id: str) -> VideoRecipe:
        """Bring a deleted recipe back with every revision; ``RecipeGone`` if the entry is not in the archive."""

        recipe = self._shelf.restore(entry_id)
        if recipe is None:
            raise RecipeGone(f"{entry_id} has no readable revision")
        return recipe

    def reorder(
        self,
        ids: Sequence[str],
        expected_order_revision: int,
        *,
        surface: str = "",
        receipt: str = "",
    ) -> RecipeOrder:
        """Save the order (the owner's, across pictures and clips). ``RecipeChanged`` when it was ordered meanwhile;
        a receipt already saved returns the order as it is."""

        try:
            return save_order(
                self._store, ids, receipt=receipt, expected_revision=expected_order_revision
            )
        except ProfileError as error:
            raise RecipeInvalid("setting_invalid", str(error)) from error

    def reorder_slots(
        self,
        ids: Sequence[str],
        expected_order_revision: int,
        *,
        surface: str = "",
        receipt: str = "",
    ) -> RecipeOrder:
        """Put ``ids`` in that order within the slots they already hold (RC-1, design 6.7).

        The stored order is the whole list as shown (pictures and clips): the ids not named keep their places, so a
        phone that sends 200 of 300 recipes, or a desktop group moved by one row, leaves everything else where it
        was. ``RecipeChanged`` when the order was saved meanwhile; a receipt already saved answers with the order as
        it is; ``RecipeInvalid`` when none of the ids is a recipe.
        """

        from src.app.phone_control.sections_recipes import display_ids

        current = load_order(self._store)
        if receipt and receipt in current.receipts:
            return current
        if current.revision != expected_order_revision:
            raise RecipeChanged(
                f"the recipe order is at revision {current.revision}, not {expected_order_revision}"
            )
        shown = display_ids(self._service, current)
        if not set(ids) & set(shown):
            raise RecipeInvalid("choice_unavailable", "none of those is a stored recipe")
        return self.reorder(
            merge_order(shown, ids), expected_order_revision, surface=surface, receipt=receipt
        )

    def display_order(self) -> tuple[str, ...]:
        """Every recipe id, pictures and clips, in the order the owner sees them."""

        from src.app.phone_control.sections_recipes import display_ids

        return display_ids(self._service, load_order(self._store))

    # -- listeners -------------------------------------------------------------------------------------------------

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Called after any write of the directory, on the writer's thread; a GUI hops to its own thread."""

        self._store.state.add_listener(callback)

    def remove_listener(self, callback: Callable[[], None]) -> None:
        self._store.state.remove_listener(callback)


def library_of(app: Any) -> ClipRecipeLibrary | None:
    """The clip recipe library of a running app (``app.generation_profiles.service``), or ``None`` without a profile
    store (no app, or a StableNew from before the recipes)."""

    profiles = getattr(app, "generation_profiles", None) if app is not None else None
    service = getattr(profiles, "service", None)
    if getattr(service, "video_recipes", None) is None:
        return None
    return library_for(service)


def library_for(service: Any) -> ClipRecipeLibrary:
    """The library of a ``GenerationProfileService`` (the lock and change count are the directory's, so any number
    of these over one directory stay one library)."""

    return ClipRecipeLibrary(service)
