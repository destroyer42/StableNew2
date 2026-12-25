"""RECIPES-TABS: the image recipes and what the desktop's Recipes tab does with them.

An image recipe is a Custom generation profile, bound to one model: the desktop model picker's own and the phone's. This
service adds no store, lock or order file. It reads and writes through ``GenerationProfileService`` as the phone's recipe
controls do, and orders through ``ClipRecipeLibrary.reorder_slots``, which moves only the ids it is given, so the clips
keep their places.

Every write names the revision it read (``RecipeChanged`` when another writer got there first, ``RecipeGone`` when the
recipe was deleted meanwhile). Nothing here touches Tk, queues or builds a job: a window runs every call on a worker.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.app.clip_recipe_library import RecipeChanged, RecipeGone, RecipeInvalid, library_for
from src.controller.recipe_extras_service import RecipeFit, recipe_model_name
from src.generation_profiles.contract import KIND_CUSTOM, GenerationProfile, ProfileRef
from src.generation_profiles.extras import RecipeExtras
from src.generation_profiles.recipe_order import RecipeOrder, load_order, ordered
from src.gui_v2.recipe_extras_view import RecipeEdit

__all__ = [
    "ImageRecipe",
    "ImageRecipeEdit",
    "ImageRecipeLibrary",
    "ImageSnapshot",
    "RecipeChanged",
    "RecipeGone",
    "RecipeInvalid",
    "image_library_of",
    "settings_line",
]

#: The settings the line names in its own words and order; the rest follow as "key value".
_LINE: tuple[tuple[str, str], ...] = (
    ("sampler", "{}"),
    ("scheduler", "{}"),
    ("steps", "{} steps"),
    ("cfg", "CFG {}"),
    ("vae", "VAE {}"),
)
#: A saved text longer than this is words, not a setting.
_SHORT = 40
_WORDS = ("prompt", "negative", "motion", "text", "instruction")


def _is_words(key: str, value: Any) -> bool:
    return isinstance(value, str) and (len(value) > _SHORT or any(word in key for word in _WORDS))


def _shown(value: Any) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    return f"{value:g}" if isinstance(value, float) else str(value)


def settings_line(values: Mapping[str, Any], extras: RecipeExtras | None = None) -> str:
    """A recipe's settings in one line: ``Euler a · 28 steps · CFG 5 · 832 x 1216 · denoise 0.4 · 2 LoRAs``."""

    rest = {key: value for key, value in values.items() if value not in (None, "")}
    parts = [form.format(_shown(rest.pop(key))) for key, form in _LINE if key in rest]
    if "width" in rest and "height" in rest:
        parts.append(f"{_shown(rest.pop('width'))} x {_shown(rest.pop('height'))}")
    parts += [
        f"{key.replace('_', ' ')} {_shown(value)}"
        for key, value in rest.items()
        if isinstance(value, str | int | float) and not _is_words(key, value)
    ]
    if extras is not None:
        if extras.positive or extras.negative:
            parts.append("adds text")
        if extras.loras:
            parts.append(f"{len(extras.loras)} LoRA{'s' if len(extras.loras) != 1 else ''}")
    return " · ".join(parts)


@dataclass(frozen=True)
class ImageRecipe:
    """One image recipe as the list shows it."""

    recipe_id: str
    revision: int
    name: str
    #: What it is for, in the phone's words ("New pictures", "Fix face", ...).
    purpose: str
    model: str
    settings: str
    #: Everything a person reads in it, for Find and for the content-visibility check.
    words: str
    created_at: str
    surface: str


@dataclass(frozen=True)
class ImageSnapshot:
    """The image recipes in the owner's order and the revision of that order."""

    entries: tuple[ImageRecipe, ...]
    order_revision: int
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ImageRecipeEdit(RecipeEdit):
    """The text and LoRAs of one image recipe, with the revision the editor opened."""

    recipe_id: str = ""
    revision: int = 0
    favorite: bool = False

    @property
    def explanation(self) -> str:
        return (
            "This changes the text and LoRAs of this recipe; its settings stay as saved. "
            "Only a model's favorite recipe adds them to its jobs, on top of the PromptPack and the app-wide text. "
            + (
                "This recipe is its model's favorite."
                if self.favorite
                else "This recipe is not its model's favorite now; saving does not change that."
            )
        )


class ImageRecipeLibrary:
    """The image recipes of one generation profile store (see the module docstring)."""

    def __init__(self, service: Any, fit: RecipeFit | None = None) -> None:
        self._service = service
        self._store = service.store
        self._fit = fit or RecipeFit()

    # -- reading ---------------------------------------------------------------------------------------------------

    def _recipe(self, profile: GenerationProfile) -> ImageRecipe:
        from src.app.phone_control.sections_recipes import LABELS, image_entry

        entry = image_entry(profile)
        values, extras = entry["values"], profile.extras
        words = [value for key, value in values.items() if _is_words(key, value)]
        words += [extras.positive, extras.negative, *(name for name, _strength in extras.loras)]
        return ImageRecipe(
            recipe_id=profile.profile_id,
            revision=profile.revision,
            name=profile.name,
            purpose=LABELS.get(entry["target"], ""),
            model=entry.get("model_label", ""),
            settings=settings_line(values, extras),
            words=" ".join(word for word in words if word),
            created_at=profile.created_at,
            surface=entry["source"],
        )

    def snapshot(self) -> ImageSnapshot:
        """The image recipes the phone lists too, in the owner's order (never ordered first, newest first)."""

        order = load_order(self._store)
        found = [self._recipe(profile) for profile in self._store.list_latest(KIND_CUSTOM)]
        entries = ordered(
            [recipe for recipe in found if recipe.purpose],
            order.order,
            ident=lambda recipe: recipe.recipe_id,
            newest=lambda recipe: (recipe.created_at, recipe.recipe_id),
        )
        notes = tuple(n for n in self._store.diagnostics if n.startswith(f"skipped {KIND_CUSTOM}/"))
        return ImageSnapshot(tuple(entries), order.revision, notes)

    def _load(self, recipe_id: str) -> GenerationProfile:
        profile: GenerationProfile | None = self._store.load(ProfileRef(KIND_CUSTOM, recipe_id))
        if profile is None:
            raise RecipeGone(f"{recipe_id} is not stored")
        return profile

    def edit(self, recipe_id: str) -> ImageRecipeEdit:
        """What the text and LoRAs dialog opens with: the recipe as stored now."""

        profile = self._load(recipe_id)
        model = recipe_model_name(profile.model)
        support = self._fit.support(model)
        used = self._service.recipe_in_use(model)
        return ImageRecipeEdit(
            model=model,
            title=profile.model.display_name,
            name=profile.name,
            update=True,
            extras=profile.extras,
            negative_supported=support.negative,
            support_lines=tuple(support.lines()),
            policy=self._service.resolve(model).policy,
            recipe_id=recipe_id,
            revision=profile.revision,
            favorite=used is not None and used.profile_id == recipe_id,
        )

    # -- writing ---------------------------------------------------------------------------------------------------

    def _save(
        self, recipe_id: str, revision: int, name: str, extras: RecipeExtras | None
    ) -> ImageRecipe:
        from src.app.phone_control.plan import ActionRefused
        from src.app.phone_control.recipes import recipe_name

        try:
            clean = recipe_name(name)
        except ActionRefused as error:
            raise RecipeInvalid(
                error.detail, "A recipe name is 1 to 60 characters, without a slash."
            ) from error
        profile = self._load(recipe_id)
        if profile.revision != revision:
            raise RecipeChanged(f"{recipe_id} is at revision {profile.revision}, not {revision}.")
        # Without ``phone_values`` and ``provenance`` the service keeps the recipe's phone part (its form and values).
        saved = self._service.save_custom(
            clean,
            recipe_model_name(profile.model),
            dict(profile.settings),
            update_ref=ProfileRef(KIND_CUSTOM, recipe_id),
            select=False,
            expected_revision=revision,
            extras=extras,
        )
        return self._recipe(saved)

    def rename(self, recipe_id: str, name: str, *, expected_revision: int) -> ImageRecipe:
        """The recipe's next revision under a new name; its settings, text and LoRAs stay."""

        return self._save(recipe_id, expected_revision, name, None)

    def save_extras(self, edit: ImageRecipeEdit, name: str, extras: RecipeExtras) -> ImageRecipe:
        """The recipe's next revision with this text and these LoRAs; what is selected and favorite stays."""

        problems = self._fit.problems(edit.model, extras, fresh=True)
        if problems:
            raise RecipeInvalid("setting_invalid", " ".join(problems))
        return self._save(edit.recipe_id, edit.revision, name, extras)

    def delete(self, recipe_id: str, *, expected_revision: int) -> str:
        """Move the recipe to the archive; the archive entry, for :meth:`restore`."""

        if not self._service.delete_custom(
            recipe_id, surface="desktop", expected_revision=expected_revision
        ):
            raise RecipeGone(f"{recipe_id} is not stored")
        entries = self._store.archived(KIND_CUSTOM)
        return next(str(item["entry_id"]) for item in entries if item["profile_id"] == recipe_id)

    def restore(self, entry_id: str) -> ImageRecipe:
        """Bring a deleted recipe back with every revision."""

        return self._recipe(self._load(self._store.restore_archived(KIND_CUSTOM, entry_id)))

    def reorder(self, ids: Sequence[str], expected_order_revision: int) -> RecipeOrder:
        """Put ``ids`` in that order within the places they hold; clips and unnamed pictures keep theirs."""

        return library_for(self._service).reorder_slots(
            ids, expected_order_revision, surface="desktop"
        )

    # -- listeners -------------------------------------------------------------------------------------------------

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Called after any write of the profile directory, on the writer's thread."""

        self._store.state.add_listener(callback)

    def remove_listener(self, callback: Callable[[], None]) -> None:
        self._store.state.remove_listener(callback)


def image_library_of(app: Any) -> ImageRecipeLibrary | None:
    """The image recipes of a running app, or ``None`` without a profile store."""

    profiles = getattr(app, "generation_profiles", None) if app is not None else None
    service = getattr(profiles, "service", None)
    return ImageRecipeLibrary(service) if getattr(service, "video_recipes", None) else None
